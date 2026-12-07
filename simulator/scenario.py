"""The scenario reader: a scenario file, as formats/first-loop.toml shows it,
read into named participants, and the draw every run takes its chance from.

Standard library only. It reads no chain, demo or running process, so every
way of running a scenario reads it the same way. A file that cannot be run is
refused before anything starts with a ScenarioError carrying one of the codes
below and the name of the entry at fault.
"""
from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

SCENARIO_UNREADABLE = "SCENARIO_UNREADABLE"
UNKNOWN_FIELD = "UNKNOWN_FIELD"
DUPLICATE_NAME = "DUPLICATE_NAME"
UNKNOWN_NAME = "UNKNOWN_NAME"
PRICE_NOT_ON_FACE = "PRICE_NOT_ON_FACE"
# [deployment]'s refusals are the rulebook's own words for an announcement (R-25).
NOT_ADJUSTABLE = "NOT_ADJUSTABLE"
VALUE_OUT_OF_RANGE = "VALUE_OUT_OF_RANGE"
IDENTITY_NOT_WHOLE = "IDENTITY_NOT_WHOLE"
# A candidate rule set (`candidate`): one this checkout does not hold, and a
# run its one implementation cannot make.
NO_CANDIDATE = "NO_CANDIDATE"
CANDIDATE_NOT_LIVE = "CANDIDATE_NOT_LIVE"
# What is said beside every outcome of a run under a candidate, after its name.
CANDIDATE_SAYS = "one implementation: the calculator; no contract"

LPT_WEI = 10**18
MILLION = 10**6
MAX_FACES = 100  # a price is 1 to 100 whole faces of its node
ONE_AFTER_ANOTHER, AT_ONCE = "one_after_another", "at_once"  # an app's `send`
SHORT = "leave_when_short"  # the strategy that acts on its operator's cash
STAY = "stay_with_last"  # the route whose option, first_route, names another route
# An app's `via`: Builder Core embedded (the default), or the inference gateway,
# whose task is `steps` calls one after another, each carrying the last answer.
EMBEDDED, GATEWAY = "builder_core", "inference_gateway"
GATEWAY_RUNNER = "tiny-model"  # the one runner a gateway app's calls reach: the demos' tiny model
GATEWAY_CAPACITY = 2  # the least capacity of an offer a gateway app calls: its call, and the last call's slot
DEPLOYMENT = "full-local.json"  # the deployment a live run pins, in deployments/: its signers' price limit binds every offer
# Each orchestrator strategy's options: keys of its entry that no other strategy takes, each required. A
# delegator strategy's options are in strategies.STRATEGIES, beside the strategy.
OPTIONS = {"switch_capability": ("patience_rounds",), "draw_stake": ("step_millionths",),
           "leave_when_unpaid": ("unpaid_rounds", "least_fees_micro_usdc"), "flip_terms": ("flip_rounds",),
           "set_terms": ("reward_cut_millionths", "fee_kept_millionths"), "leave_when_short": ("cover_rounds",)}
# Each validator strategy's options, the same way: required ones, then optional ones.
VALIDATOR_OPTIONS = {"late": (("late_rounds",), ()), "colluding": ((), ("validator_group",))}

# [deployment]: the parameters a scenario may change, by their shared-examples
# names, with R-25's group and range for each. A changed value comes into force
# by the authority's announcement, before the file's round 1. A group named in
# part takes the rulebook's values for the rest. R-25 lets the schedule (group 3)
# and the buyback values (groups 9 and 10) change too; the simulator does not
# change them, and refuses them UNKNOWN_NAME. The buyback's cuts (group 8) are
# set for the whole run, in [deployment] only: an announcement of them during
# the run is refused UNKNOWN_NAME, as the buyback case reads them fixed for the run.
MOST_ROUNDS = 840
ADJUSTABLE = {
    "node_cut_millionths": ("fee", 0, MILLION),
    "node_emission_share_millionths": ("emission", 0, MILLION),
    "validator_emission_share_millionths": ("emission", 0, MILLION),
    "treasury_emission_share_millionths": ("emission", 0, MILLION),
    "reward_delay_rounds": ("reward-delay", 1, MOST_ROUNDS),
    "validator_set_size": ("set-size", None, 33),  # from the size in force
    "unbonding_period_rounds": ("unbonding", 1, MOST_ROUNDS),
    # Group 8 is not an identity (R-25): the burn is a share of what is bought,
    # the two cuts shares of what is not burned, together at most the whole.
    "buyback_burn_ppm": ("buyback-cuts", 0, MILLION),
    "buyback_treasury_ppm": ("buyback-cuts", 0, MILLION),
    "buyback_validator_ppm": ("buyback-cuts", 0, MILLION),
}
CUTS = ("buyback_treasury_ppm", "buyback_validator_ppm")
FIXED_FOR_RUN = ("buyback_burn_ppm",) + CUTS
NOT_TAKEN = ("emission_half_life_rounds", "buyback_twap_seconds", "buyback_max_slippage_ppm", "buyback_every_rounds")


class ScenarioError(Exception):
    def __init__(self, code: str, name: str, detail: str):
        super().__init__(f"{code}: {name}: {detail}")
        self.code, self.name, self.detail = code, name, detail


@dataclass(frozen=True)
class Offer:
    capability: str
    price_micro_usdc: int  # what a job settles, P
    capacity: int  # the runner's jobs at once
    cost_micro_usdc: int  # an assumption, not a measurement
    faces: int  # k: P is k whole faces of the node

    @property
    def advertised_micro_usdc(self) -> int:
        """The node advertises P - 1, so a job sends exactly k tickets."""
        return self.price_micro_usdc - 1


@dataclass(frozen=True)
class Orchestrator:
    name: str
    self_stake_lpt: int
    face_micro_usdc: int
    offers: tuple[Offer, ...]  # what it offers once it has entered
    strategy: str = "hold"
    # Offers it does not make when it enters and its strategy may make later.
    may_offer: tuple[Offer, ...] = ()
    enter_round: int = 1  # the file's round its node starts, registers, bonds and offers in
    switch_cost_micro_usdc: int = 0  # the operator's assumed cost of serving another capability
    patience_rounds: int = 0  # switch_capability's option
    step_millionths: int = 0  # draw_stake's option
    unpaid_rounds: int = 0  # leave_when_unpaid's options
    least_fees_micro_usdc: int = 0
    # The validator role (formats/README.md, "Validators"): its strategy, or
    # None for a node that never opts in, and that strategy's options.
    validator: str | None = None
    late_rounds: int = 0  # late: the rounds its votes trail honest's by
    validator_group: str = ""  # colluding: the group it votes with
    fail_millionths: int = 0  # the share of the jobs sent to it that fail, drawn per job
    flip_rounds: int = 0  # flip_terms' option
    reward_cut_millionths: int = 0  # set_terms' options: the reward cut and fee share it holds
    fee_kept_millionths: int = 0
    owner: str | None = None  # the actor whose accounts it is among, for the report only; in no view
    # Its operator's working capital at the start, micro-USDC: None keeps no cash
    # (formats/README.md, "Operators that act on their cash").
    cash_micro_usdc: int | None = None
    cover_rounds: int = 0  # leave_when_short's option: the rounds of its last loss its cash must cover

    def terms(self, capability: str) -> Offer | None:
        """Its terms for a capability: of its offers, else of may_offer."""
        return next((x for x in self.offers + self.may_offer if x.capability == capability), None)


@dataclass(frozen=True)
class App:
    name: str
    budget_micro_usdc: int
    route: str
    demand: dict[str, int]  # base jobs a round, by capability
    vary_millionths: int
    demand_from: tuple[tuple[int, dict[str, int]], ...] = ()  # (round, base from that round on), rounds ascending
    send: str = ONE_AFTER_ANOTHER  # how a round's jobs go: one after another, or all at once
    first_route: str | None = None  # stay_with_last: the route of a job with no last choice to stay with
    owner: str | None = None  # the actor whose accounts it is among, for the report only; in no view
    via: str = EMBEDDED  # how its jobs reach the network
    steps: int = 1  # a gateway app's calls a task; its demand counts tasks

    @property
    def calls(self) -> str:
        """A gateway app's one capability (scenario.gateway_app)."""
        return next(c for d in (self.demand, *(x for _, x in self.demand_from)) for c in d)

    def demand_at(self, round_: int) -> dict[str, int]:
        """The base demand in force in the file's round: `demand`, or the
        last step of `demand_from` whose round is at or before it."""
        base = self.demand
        for start, step in self.demand_from:
            if start <= round_:
                base = step
        return base


@dataclass(frozen=True)
class Delegator:
    name: str
    lpt: int
    strategy: str
    start_on: str
    options: tuple[tuple[str, int | str], ...] = ()  # its strategy's options, each the entry's value or the default
    member: int = 1  # its place in its entry, from 1: an entry without count is one member
    owner: str | None = None  # the actor whose accounts it is among, for the report only; in no view

    def option(self, key: str) -> int | str:
        """The value of one of its strategy's options (strategies.STRATEGIES):
        the entry's, else the option's default."""
        import strategies
        return dict(self.options).get(key, strategies.STRATEGIES[self.strategy].options[key].default)


@dataclass(frozen=True)
class Buyback:
    """[buyback]: the reserves the test pool is seeded with, a stand-in price
    and depth: pool_usdc_micro_usdc / pool_lpt micro-USDC per LPT. `buys`
    is when the deployed Buyback buys: once after the drain, or on the
    deployment's schedule during the run."""
    pool_usdc_micro_usdc: int
    pool_lpt: int
    buys: str = "after_drain"


@dataclass(frozen=True)
class Trade:
    """One of a trader's named trades, in the file's round: `swap` of USDC
    for LPT (usdc_micro_usdc), of LPT for USDC (lpt_wei), or `mint`, adding
    both to the pool's depth."""
    round: int
    act: str
    usdc_micro_usdc: int = 0
    lpt_wei: int = 0

    def inputs(self) -> dict:
        """What the trade sends, by the record's names: wei as a decimal string."""
        out = {}
        if self.usdc_micro_usdc:
            out["usdc_micro_usdc"] = self.usdc_micro_usdc
        if self.lpt_wei:
            out["lpt_wei"] = str(self.lpt_wei)
        return out


@dataclass(frozen=True)
class Trader:
    """A trader that moves the test pool's price and depth: `path` sends its
    named trades, each in its round, whatever it sees."""
    name: str
    strategy: str
    trades: tuple[Trade, ...]


@dataclass(frozen=True)
class Announcement:
    """One group announced by the Parameters' authority in the file's round:
    the whole group's values in R-25's order, the names the entry gave, and
    the file round the change counts from (R-25's notice)."""
    round: int
    group: str  # as lp2-params spells it
    values: tuple[int, ...]
    named: tuple[tuple[str, int], ...]
    counts_from_round: int

    @property
    def whole(self) -> dict[str, int]:
        """Every parameter of the group, by name, as the announcement sets it."""
        names = [k for k, (g, _, _) in ADJUSTABLE.items() if g == self.group]
        return dict(zip(names, self.values))


@dataclass(frozen=True)
class Fault:
    """A service down for a while: an orchestrator's node stopped at step 1
    of `from_round` and started again at step 1 of `back_round`; or the
    keeper stopped once `from_round` has started and started again once
    that round has lasted 50 + `late_blocks` blocks."""
    service: str  # "orchestrator" or "keeper"
    from_round: int
    node: str | None = None
    back_round: int | None = None
    late_blocks: int | None = None

    def down(self, round_: int) -> bool:
        """The node is down in the file's round."""
        return self.service == NODE_SERVICE and self.from_round <= round_ < self.back_round


@dataclass(frozen=True)
class Scenario:
    name: str
    seed: int
    rounds: int
    capabilities: dict[str, str]  # capability: its runner
    orchestrators: tuple[Orchestrator, ...]
    apps: tuple[App, ...]
    delegators: tuple[Delegator, ...]
    deployment: dict[str, int] = field(default_factory=dict)  # the changed parameters, by name
    buyback: Buyback | None = None  # the test pool's seed for one buy after the drain, or none
    hold_ms: dict[str, int] = field(default_factory=dict)  # capability: how long its runner holds a job, when named
    traders: tuple[Trader, ...] = ()
    announcements: tuple[Announcement, ...] = ()  # in the order they are sent
    faults: tuple[Fault, ...] = ()  # in the file's order
    # The stated price a leave_when_short operator sells its LPT at, micro-USDC per whole LPT; None when not set.
    lpt_price_micro_usdc: int | None = None
    # The rule set the run's figures are read under (figures.py): None, the rulebook's, or a candidate's name.
    candidate: str | None = None

    @property
    def gateway_apps(self) -> tuple[App, ...]:
        return tuple(a for a in self.apps if a.via == GATEWAY)

    def down(self, node: str, round_: int) -> bool:
        """The node is stopped by a fault in the file's round."""
        return any(f.node == node and f.down(round_) for f in self.faults)

    def in_force(self, round_: int) -> dict[str, int]:
        """The values other than the rulebook's in force in the file's round:
        [deployment], then each announcement counting by then."""
        return in_force(self.deployment, self.announcements, round_)

    def announced(self, round_: int) -> list[Announcement]:
        return [a for a in self.announcements if a.round == round_]

    def trades(self, trader: Trader, round_: int) -> list[Trade]:
        """A path trader's trades in the file's round, in the file's order."""
        return [t for t in trader.trades if t.round == round_]

    @property
    def on_schedule(self) -> bool:
        return self.buyback is not None and self.buyback.buys == "on_schedule"

    def draw(self, name: str, round_: int, purpose: str) -> int:
        return draw(self.seed, name, round_, purpose)

    def jobs(self, app: App, capability: str, round_: int) -> int:
        """The jobs an app sends for a capability in the file's round."""
        return jobs(app, capability, round_, lambda purpose: self.draw(app.name, round_, purpose))


def jobs(app: App, capability: str, round_: int, draw) -> int:
    """The jobs an app sends for a capability in the file's round, from the
    base demand in force then, `draw(purpose)` being its draw for the round."""
    base = app.demand_at(round_).get(capability, 0)
    vary = base * app.vary_millionths // MILLION
    if vary == 0:
        return base
    return base - vary + draw(f"demand/{capability}") % (2 * vary + 1)


def draw(seed: int, name: str, round_: int, purpose: str) -> int:
    """The first 8 bytes, big-endian, of SHA-256 of <seed>/<name>/<round>/<purpose>."""
    text = f"{seed}/{name}/{round_}/{purpose}"
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


# --- reading ----------------------------------------------------------------

TOP = {"name": str, "seed": int, "rounds": int, "capabilities": dict,
       "orchestrators": list, "apps": list, "delegators": list, "deployment": dict,
       "buyback": dict, "traders": list, "announcements": list, "faults": list, "lpt_price_micro_usdc": int,
       "candidate": object}
TOP_REQUIRED = ("name", "seed", "rounds", "capabilities")
CAPABILITY = {"runner": str, "hold_ms": int}
# An orchestrator's or app's `count` is read by members(), before its entry.
ORCHESTRATOR = {"name": str, "self_stake_lpt": int, "offers": list, "ticket_face_micro_usdc": int, "strategy": str,
                "may_offer": list, "enter_round": int, "switch_cost_micro_usdc": int, "patience_rounds": int,
                "step_millionths": int, "unpaid_rounds": int, "least_fees_micro_usdc": int,
                "validator": str, "late_rounds": int, "validator_group": str, "fail_millionths": int,
                "flip_rounds": int, "reward_cut_millionths": int, "fee_kept_millionths": int, "owner": str,
                "cash_micro_usdc": int, "cover_rounds": int}
OFFER = {"capability": str, "price_micro_usdc": int, "capacity": int, "cost_micro_usdc": int}
APP = {"name": str, "budget_micro_usdc": int, "route": str, "demand": dict, "vary_millionths": int,
       "demand_from": list, "send": str, "first_route": str, "owner": str, "via": str, "steps": int}
# The keys a counted entry may give as a list, one item per member: the
# orchestrator's own and each offer's. Every other key is one value for all members.
LISTED = ("self_stake_lpt", "ticket_face_micro_usdc")
OFFER_LISTED = ("price_micro_usdc",)
STEP = {"round": int, "demand": dict}
BUYBACK = {"pool_usdc_micro_usdc": int, "pool_lpt": int, "buys": str}
BUYS = ("after_drain", "on_schedule")
TRADER = {"name": str, "count": int, "strategy": str, "trades": list}
TRADER_STRATEGIES = ("path",)
# A trade is exactly one of these, each key of it required.
TRADES = {("usdc_in_micro_usdc",): "swap", ("lpt_in",): "swap", ("add_usdc_micro_usdc", "add_lpt"): "mint"}
TRADE = {"round": int, "usdc_in_micro_usdc": int, "lpt_in": int, "add_usdc_micro_usdc": int, "add_lpt": int}
ANNOUNCEMENT = {"round": int, "values": dict}
# [[faults]]: each service's keys, beside `service`, each required with it and
# refused on another service, as a strategy's options are.
NODE_SERVICE, KEEPER_SERVICE = "orchestrator", "keeper"
FAULT_KEYS = {NODE_SERVICE: ("node", "from_round", "back_round"), KEEPER_SERVICE: ("from_round", "late_blocks")}
FAULT = {"service": str, "node": str, "from_round": int, "back_round": int, "late_blocks": int}
ROUND_BLOCKS = 50  # a round's length in blocks (R-18): a stopped keeper's round lasts this and its late blocks
MOST_LATE_BLOCKS = 500
NOTICE_ROUNDS = 7  # a change announced in round r counts from r + 7 (R-25)
# R-25's group numbers, by the names lp2-params spells them.
GROUP_NUMBERS = {"fee": 1, "emission": 2, "reward-delay": 4, "set-size": 5, "unbonding": 7, "buyback-cuts": 8}
UINT112 = 2**112 - 1  # the pool's reserves are v2's 112-bit numbers
# A delegator entry's keys; its strategy's options are strategies.STRATEGIES' (delegator_options()).
DELEGATOR = {"name": str, "count": int, "lpt": int, "strategy": str, "start_on": str, "owner": str}
OPTIONAL = {"ticket_face_micro_usdc", "vary_millionths", "count", "demand_from", "strategy", "hold_ms", "send",
            "first_route", "buys", "may_offer", "enter_round",
            "switch_cost_micro_usdc", "patience_rounds", "step_millionths", "unpaid_rounds", "least_fees_micro_usdc",
            "validator", "late_rounds", "validator_group", "fail_millionths", "flip_rounds", "owner",
            "reward_cut_millionths", "fee_kept_millionths", "via", "steps", "cash_micro_usdc", "cover_rounds",
            "lpt_price_micro_usdc"}
# Whole numbers that must be at least one; every other whole number is at least zero.
POSITIVE = {"rounds", "capacity", "ticket_face_micro_usdc", "count", "pool_usdc_micro_usdc", "pool_lpt",
            "usdc_in_micro_usdc", "lpt_in", "add_usdc_micro_usdc", "add_lpt", "enter_round", "patience_rounds",
            "step_millionths", "unpaid_rounds", "late_rounds", "flip_rounds", "steps", "cover_rounds",
            "lpt_price_micro_usdc"}


def read(path: str | Path) -> Scenario:
    try:
        text = Path(path).read_text()
    except (OSError, UnicodeDecodeError) as error:
        raise ScenarioError(SCENARIO_UNREADABLE, str(path), str(error)) from None
    return parse(text)


def parse(text: str) -> Scenario:
    import strategies  # the routes and strategies it has; strategies.py imports this module
    try:
        top = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError) as error:  # ValueError: a number past Python's digit limit
        raise ScenarioError(SCENARIO_UNREADABLE, "the file", str(error)) from None
    entry(top, TOP, "the file", required=TOP_REQUIRED)
    names: set[str] = set()

    def claim(name: str) -> str:
        valid(name)
        if name in names:
            raise ScenarioError(DUPLICATE_NAME, name, "two participants have this name")
        names.add(name)
        return name

    capabilities, hold_ms = {}, {}
    for capability, spec in top["capabilities"].items():
        if not isinstance(spec, dict):
            raise ScenarioError(SCENARIO_UNREADABLE, capability, "a capability is a table with its runner")
        entry(spec, CAPABILITY, capability)
        capabilities[capability] = spec["runner"]
        if "hold_ms" in spec:
            hold_ms[capability] = spec["hold_ms"]

    orchestrators = []
    counted: dict[str, list[str]] = {}  # each counted orchestrator entry's name: its members, in order
    for raw in members(table_list(top, "orchestrators"), claim, counted, LISTED, OFFER_LISTED):
        entry(raw, ORCHESTRATOR, raw.get("name"), required=("name", "self_stake_lpt", "offers"))
        name = claim(raw["name"])
        offers = []
        for key in ("offers", "may_offer"):
            for item in raw.get(key, []):
                if not isinstance(item, dict):
                    raise ScenarioError(SCENARIO_UNREADABLE, name, f"each of {key} is a table")
                entry(item, OFFER, name)
                known(item["capability"], capabilities, name, "capability")
                if any(o["capability"] == item["capability"] for o, _ in offers):
                    raise ScenarioError(DUPLICATE_NAME, name, f"two offers for {item['capability']}")
                offers.append((item, key))
        if not raw["offers"]:
            raise ScenarioError(SCENARIO_UNREADABLE, name, "a node offers at least one capability")
        face = raw.get("ticket_face_micro_usdc", min(o["price_micro_usdc"] for o, key in offers if key == "offers"))
        checked = {"offers": [], "may_offer": []}
        for o, key in offers:
            checked[key].append(Offer(o["capability"], o["price_micro_usdc"], o["capacity"], o["cost_micro_usdc"],
                                      on_face(o["price_micro_usdc"], face, name, o["capability"])))
            within_ceiling(name, checked[key][-1])
        strategy = raw.get("strategy", "hold")
        known(strategy, strategies.ORCHESTRATOR_STRATEGIES, name, "orchestrator strategy")
        validator = raw.get("validator")
        if validator is not None:
            known(validator, strategies.VALIDATOR_STRATEGIES, name, "validator strategy")
        validator_options(raw, validator)
        if raw.get("fail_millionths", 0) > MILLION:
            raise ScenarioError(SCENARIO_UNREADABLE, name, "fail_millionths is at most 1000000")
        options(raw, strategy)
        if strategy == SHORT and "cash_micro_usdc" not in raw:
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"{SHORT} acts on its cash: it needs cash_micro_usdc")
        if not raw.get("enter_round", 1) <= top["rounds"]:
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"enter_round is 1 to {top['rounds']}")
        orchestrators.append(Orchestrator(name, raw["self_stake_lpt"], face, tuple(checked["offers"]), strategy,
                                          tuple(checked["may_offer"]), raw.get("enter_round", 1),
                                          raw.get("switch_cost_micro_usdc", 0), raw.get("patience_rounds", 0),
                                          raw.get("step_millionths", 0), raw.get("unpaid_rounds", 0),
                                          raw.get("least_fees_micro_usdc", 0), validator,
                                          raw.get("late_rounds", 0), raw.get("validator_group", ""),
                                          raw.get("fail_millionths", 0), raw.get("flip_rounds", 0),
                                          raw.get("reward_cut_millionths", 0), raw.get("fee_kept_millionths", 0),
                                          owner(raw, name), raw.get("cash_micro_usdc"), raw.get("cover_rounds", 0)))
        if orchestrators[-1].enter_round > 1 and not orchestrators[-1].self_stake_lpt:
            raise ScenarioError(SCENARIO_UNREADABLE, name, "a node that enters later bonds its own stake: self_stake_lpt"
                                " is at least one")

    apps = []
    for raw in members(table_list(top, "apps"), claim, {}):
        entry(raw, APP, raw.get("name"), required=("name", "budget_micro_usdc", "route", "demand"))
        name = claim(raw["name"])
        known(raw["route"], strategies.ROUTES, name, "route")
        send = raw.get("send", ONE_AFTER_ANOTHER)
        known(send, (ONE_AFTER_ANOTHER, AT_ONCE), name, "way of sending")
        if raw["route"] == STAY:
            if "first_route" not in raw:
                raise ScenarioError(SCENARIO_UNREADABLE, name, f"{STAY} needs first_route")
            known(raw["first_route"], [r for r in strategies.ROUTES if r != STAY], name, "first route")
        elif "first_route" in raw:
            raise ScenarioError(UNKNOWN_FIELD, name, f"first_route is not an option of {raw['route']}")
        demand(raw["demand"], capabilities, name, "demand")
        vary = raw.get("vary_millionths", 0)
        if vary > MILLION:
            raise ScenarioError(SCENARIO_UNREADABLE, name, "vary_millionths is at most 1000000")
        steps = []
        for step in raw.get("demand_from", []):
            if not isinstance(step, dict):
                raise ScenarioError(SCENARIO_UNREADABLE, name, "each of demand_from is a table")
            entry(step, STEP, name)
            if not (steps[-1][0] if steps else 0) < step["round"] <= top["rounds"]:
                raise ScenarioError(SCENARIO_UNREADABLE, name, f"demand_from's rounds ascend, each once, from 1 to"
                                    f" {top['rounds']}; round {step['round']} does not")
            demand(step["demand"], capabilities, name, f"demand_from round {step['round']}")
            steps.append((step["round"], dict(step["demand"])))
        via = raw.get("via", EMBEDDED)
        known(via, (EMBEDDED, GATEWAY), name, "way to the network")
        if via == GATEWAY:
            gateway_app(raw, name, [raw["demand"], *(d for _, d in steps)], capabilities, orchestrators)
        elif "steps" in raw:
            raise ScenarioError(UNKNOWN_FIELD, name, f"steps is an option of via = \"{GATEWAY}\"")
        elif any(capabilities[c] == GATEWAY_RUNNER for d in [raw["demand"], *(d for _, d in steps)] for c in d):
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"the {GATEWAY_RUNNER} runner is reached through the"
                                f" inference gateway: an app demanding it has via = \"{GATEWAY}\"")
        apps.append(App(name, raw["budget_micro_usdc"], raw["route"], dict(raw["demand"]), vary, tuple(steps), send,
                        raw.get("first_route"), owner(raw, name), via, raw.get("steps", 1)))

    nodes = [o.name for o in orchestrators]
    if apps and not any(o.enter_round == 1 for o in orchestrators):
        raise ScenarioError(SCENARIO_UNREADABLE, "the file", "apps fund their deposit toward a node there from the start:"
                            " at least one orchestrator enters in round 1")
    delegators = []
    every_option = {k for x in strategies.STRATEGIES.values() for k in x.options}
    for raw in table_list(top, "delegators"):
        # A strategy's options are read by delegator_options(), after which keys the strategy takes: a key of
        # another strategy is UNKNOWN_FIELD whatever its value.
        entry({k: v for k, v in raw.items() if k not in every_option}, DELEGATOR, raw.get("name"),
              required=("name", "lpt", "strategy", "start_on"))
        known(raw["strategy"], strategies.STRATEGIES, raw["name"], "strategy")
        known(raw["start_on"], [*nodes, *counted], raw["name"], "node")
        for on_node in counted.get(raw["start_on"], [raw["start_on"]]):
            if next(o for o in orchestrators if o.name == on_node).enter_round > 1:
                raise ScenarioError(SCENARIO_UNREADABLE, raw["name"], f"{on_node} enters later: a starting bond is"
                                    " on a node there from the start")
        chosen = delegator_options(raw, strategies.STRATEGIES[raw["strategy"]].options)
        count = raw.get("count")
        valid(raw["name"])
        expanded = [raw["name"]] if count is None else numbered(raw["name"], count)
        # start_on naming a counted entry: member i starts on its member (i - 1) mod n.
        on = counted.get(raw["start_on"], [raw["start_on"]])
        for i, name in enumerate(expanded):
            delegators.append(Delegator(claim(name), raw["lpt"], raw["strategy"], on[i % len(on)], chosen, i + 1,
                                        owner(raw, name)))

    pool = buyback(top["buyback"]) if "buyback" in top else None
    traders = []
    for raw in table_list(top, "traders"):
        entry(raw, TRADER, raw.get("name"), required=("name", "strategy"))
        known(raw["strategy"], TRADER_STRATEGIES, raw["name"], "trader strategy")
        if "trades" not in raw:
            raise ScenarioError(SCENARIO_UNREADABLE, raw["name"], f"{raw['strategy']} needs trades")
        trades = path(raw["trades"], raw["name"], top["rounds"])
        valid(raw["name"])
        count = raw.get("count")
        for name in [raw["name"]] if count is None else numbered(raw["name"], count):
            traders.append(Trader(claim(name), raw["strategy"], trades))
    if traders and not (pool and pool.buys == "on_schedule"):
        raise ScenarioError(SCENARIO_UNREADABLE, traders[0].name, 'a trader needs [buyback] with buys = "on_schedule"')
    changed = deployment(top.get("deployment", {}))
    sells(top, orchestrators, pool)
    return Scenario(top["name"], top["seed"], top["rounds"], capabilities,
                    tuple(orchestrators), tuple(apps), tuple(delegators), changed, pool, hold_ms, tuple(traders),
                    calendar(table_list(top, "announcements"), changed, top["rounds"]),
                    faults(table_list(top, "faults"), {o.name: o.enter_round for o in orchestrators}, top["rounds"]),
                    top.get("lpt_price_micro_usdc"), candidate(top))


def candidate(top: dict) -> str | None:
    """The file's `candidate`: the name of a candidate rule set this
    checkout's calculator holds (figures.held), or None, the rulebook's."""
    if "candidate" not in top:
        return None
    name = top["candidate"]
    import figures  # the calculator says which candidates it holds
    if not isinstance(name, str) or not figures.held(rules=name):
        raise ScenarioError(NO_CANDIDATE, name if isinstance(name, str) else "the file",
                            f"candidate is {name!r}: this checkout holds no candidate rule set of that name")
    return name


def candidate_said(name: str) -> str:
    """The words every outcome of a run under a candidate begins with."""
    return f"Candidate {name}: {CANDIDATE_SAYS}"


def sells(top: dict, orchestrators: list, pool: Buyback | None) -> None:
    """leave_when_short sells its LPT to the test pool when the file buys on
    schedule, and otherwise at the file's stated price: the price is given
    with such an operator and no pool, and with no other file."""
    seller = next((o.name for o in orchestrators if o.strategy == SHORT), None)
    priced, pooled = "lpt_price_micro_usdc" in top, bool(pool and pool.buys == "on_schedule")
    if seller and pooled and priced:
        raise ScenarioError(SCENARIO_UNREADABLE, seller, f'lpt_price_micro_usdc is given while [buyback] buys = "on_schedule"'
                            f" prices {SHORT}'s sales")
    if seller and not priced and not pooled:
        raise ScenarioError(SCENARIO_UNREADABLE, seller, f"{SHORT} sells its LPT at lpt_price_micro_usdc when [buyback] does not buy"
                            " on schedule, and the price is missing")
    if not seller and priced:
        raise ScenarioError(SCENARIO_UNREADABLE, "the file", f"lpt_price_micro_usdc prices the sales of a {SHORT}"
                            " operator, and the file has none")


def not_live(s: Scenario) -> None:
    """What a live run and its estimate refuse of a file the reader takes:
    a candidate, which no contract implements, runs the fast way only."""
    if s.candidate is not None:
        raise ScenarioError(CANDIDATE_NOT_LIVE, s.candidate, f"a candidate rule set ({CANDIDATE_SAYS}) runs the fast"
                            " way only (--fast)")


def live_way(s: Scenario) -> None:
    """What a live run refuses of a file the reader takes, before it fetches
    or builds anything: a candidate (not_live), and an operator's cash and
    the stated price of a sale (formats/README.md, "Operators that act on
    their cash"), which are the fast way's alone."""
    not_live(s)
    cash = next((o.name for o in s.orchestrators if o.cash_micro_usdc is not None), None)
    if cash or s.lpt_price_micro_usdc is not None:
        raise ScenarioError(SCENARIO_UNREADABLE, cash or "the file", "an operator's cash and the stated price of a sale"
                            " are run the fast way only: a live run of them is not built")


def gateway_app(raw: dict, name: str, demands: list[dict], capabilities: dict, orchestrators: list) -> None:
    """A gateway app's own terms: its steps, one call at a time, and only
    capabilities of the gateway's runner, each offered at one ticket face by
    nodes that never fail a job. Its settlements are paired with its calls by
    their order, which holds only while each call is one near-certain ticket
    and the next call waits for it (formats/README.md, "Gateway apps")."""
    if "steps" not in raw:
        raise ScenarioError(SCENARIO_UNREADABLE, name, f"via = \"{GATEWAY}\" needs steps")
    if raw.get("send", ONE_AFTER_ANOTHER) != ONE_AFTER_ANOTHER:
        raise ScenarioError(SCENARIO_UNREADABLE, name, "a gateway app sends one call at a time: send is"
                            f" {ONE_AFTER_ANOTHER}")
    called = {c for d in demands for c in d}
    if len(called) != 1:
        raise ScenarioError(SCENARIO_UNREADABLE, name, "a gateway app calls one capability, named in its demand")
    for capability in called:
        if capabilities[capability] != GATEWAY_RUNNER:
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"a gateway app's calls reach the {GATEWAY_RUNNER} runner;"
                                f" {capability}'s runner is {capabilities[capability]}")
        for o in orchestrators:
            terms = o.terms(capability)
            if terms is not None and terms.faces != 1:
                raise ScenarioError(PRICE_NOT_ON_FACE, o.name, f"{capability}, which the gateway app {name} calls, is"
                                    f" {terms.faces} faces: each call settles one ticket, so its price is one face")
            if terms is not None and terms.capacity < GATEWAY_CAPACITY:
                raise ScenarioError(SCENARIO_UNREADABLE, o.name, f"{capability}, which the gateway app {name} calls,"
                                    f" has capacity {terms.capacity}: a call may hold its slot for a moment after"
                                    f" its answer, so a gateway app's capability has capacity {GATEWAY_CAPACITY} or more")
            if terms is not None and o.fail_millionths:
                raise ScenarioError(SCENARIO_UNREADABLE, o.name, f"the {GATEWAY_RUNNER} runner has no failure to give:"
                                    f" a node offering {capability}, which {name} calls, fails no job")


def faults(raw: list[dict], nodes: dict[str, int], rounds: int) -> tuple[Fault, ...]:
    """[[faults]]: each a `service` with its own keys. An orchestrator's node
    is down from `from_round` to before `back_round`, 1 <= from < back <=
    rounds; the keeper is stopped in `from_round` (1 to rounds) for
    `late_blocks` (1 to 500) blocks past the round's 50. A node is not down
    before its enter_round (`nodes`, by name). Two faults of one node may not
    overlap, nor two of the keeper."""
    out: list[Fault] = []
    for item in raw:
        where = f"the fault of {item.get('node') or item.get('service')}" if isinstance(item.get("service"), str) else "a fault"
        if "service" not in item:
            raise ScenarioError(SCENARIO_UNREADABLE, where, "service is missing")
        entry(item, FAULT, where, required=("service",))
        service = item["service"]
        known(service, FAULT_KEYS, where, "faulted service")
        takes = FAULT_KEYS[service]
        for key in item:
            if key != "service" and key not in takes:
                raise ScenarioError(UNKNOWN_FIELD, where, f"{key} is not a key of a fault of the {service}")
        for key in takes:
            if key not in item:
                raise ScenarioError(SCENARIO_UNREADABLE, where, f"a fault of the {service} needs {key}")
        if service == NODE_SERVICE:
            known(item["node"], nodes, where, "node")
            if not 1 <= item["from_round"] < item["back_round"] <= rounds:
                raise ScenarioError(SCENARIO_UNREADABLE, where, f"from_round < back_round, both from 1 to {rounds}")
            if item["from_round"] < nodes[item["node"]]:
                raise ScenarioError(SCENARIO_UNREADABLE, where,
                                    f"{item['node']} enters in round {nodes[item['node']]}, so it cannot be down before")
            f = Fault(service, item["from_round"], node=item["node"], back_round=item["back_round"])
            if any(g.node == f.node and g.from_round < f.back_round and f.from_round < g.back_round for g in out):
                raise ScenarioError(SCENARIO_UNREADABLE, where, f"two faults of {f.node} overlap")
        else:
            if not 1 <= item["from_round"] <= rounds:
                raise ScenarioError(SCENARIO_UNREADABLE, where, f"from_round is 1 to {rounds}")
            if not 1 <= item["late_blocks"] <= MOST_LATE_BLOCKS:
                raise ScenarioError(SCENARIO_UNREADABLE, where, f"late_blocks is 1 to {MOST_LATE_BLOCKS}")
            f = Fault(service, item["from_round"], late_blocks=item["late_blocks"])
            if any(g.service == KEEPER_SERVICE and g.from_round == f.from_round for g in out):
                raise ScenarioError(SCENARIO_UNREADABLE, where, "two faults of the keeper overlap")
        out.append(f)
    return tuple(out)


def path(raw: list, name: str, rounds: int) -> tuple[Trade, ...]:
    """A path trader's trades: each in a round from 1 to `rounds`, the rounds
    ascending, each exactly one of a buy, a sell and an addition of depth."""
    out: list[Trade] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ScenarioError(SCENARIO_UNREADABLE, name, "each of trades is a table")
        entry(item, TRADE, name, required=("round",))
        r = item["round"]
        if not (out[-1].round if out else 1) <= r <= rounds:
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"trades' rounds ascend, from 1 to {rounds}; round {r} does not")
        given = tuple(sorted(k for k in item if k != "round"))
        kind = next((act for keys, act in TRADES.items() if tuple(sorted(keys)) == given), None)
        if kind is None:
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"the trade of round {r} is not exactly one of"
                                " usdc_in_micro_usdc, lpt_in, or add_usdc_micro_usdc with add_lpt")
        usdc = item.get("usdc_in_micro_usdc", item.get("add_usdc_micro_usdc", 0))
        lpt = item.get("lpt_in", item.get("add_lpt", 0)) * LPT_WEI
        if usdc > UINT112 or lpt > UINT112:
            raise ScenarioError(VALUE_OUT_OF_RANGE, name, f"the trade of round {r} passes the pool's 112-bit reserve")
        out.append(Trade(r, kind, usdc, lpt))
    return tuple(out)


def checked_value(where: str, key: str, value, in_force: dict[str, int], rulebook: dict[str, int],
                  during_run: bool = False) -> None:
    """One named parameter, as R-25 checks an announcement of it: a name of
    the shared examples, a whole number, one the simulator changes (the
    buyback's cuts not during the run), of a group, in its group's range
    (set-size from the size in force)."""
    if key not in rulebook:
        raise ScenarioError(UNKNOWN_FIELD, where, f"{key} is not a parameter of the shared examples")
    if not isinstance(value, int) or isinstance(value, bool):
        raise ScenarioError(SCENARIO_UNREADABLE, where, f"{key} is a whole number")
    if key in NOT_TAKEN or (during_run and key in FIXED_FOR_RUN):
        raise ScenarioError(UNKNOWN_NAME, where, f"the simulator does not change {key}"
                                                 + (" during a run" if key in FIXED_FOR_RUN else ""))
    if key not in ADJUSTABLE:
        raise ScenarioError(NOT_ADJUSTABLE, where, f"{key} has no group of R-25: it is fixed at deployment")
    _, least, most = ADJUSTABLE[key]
    least = in_force[key] if least is None else least
    if not least <= value <= most:
        raise ScenarioError(VALUE_OUT_OF_RANGE, where, f"{key} is {least} to {most}")


def group_values(group: str, values: dict[str, int]) -> list[int]:
    """A group's values in R-25's order, from every parameter's value."""
    if group == "fee":
        return [values["node_cut_millionths"], MILLION - values["node_cut_millionths"]]
    return [values[k] for k, (g, _, _) in ADJUSTABLE.items() if g == group]


def in_force(changed: dict[str, int], calendar: tuple[Announcement, ...], round_: int) -> dict[str, int]:
    """The values other than the rulebook's in force in the file's round."""
    if not calendar:
        return changed
    values = {**changed}
    for a in calendar:
        if a.counts_from_round <= round_:
            values.update(a.whole)
    rulebook = rulebook_parameters()
    return {k: v for k, v in values.items() if v != rulebook[k]}


def calendar(raw: list[dict], changed: dict[str, int], rounds: int) -> tuple[Announcement, ...]:
    """[[announcements]]: each entry's groups, checked as [deployment] is
    under the values in force at its round, one Announcement per group in
    ascending group number, the entries in round order (of one round, the
    file's). A group is announced whole: what the entry leaves out takes
    the value in force. A change counts from round r + 7, which the run must
    reach; a group still pending may not be announced again."""
    if not raw:
        return ()
    rulebook = rulebook_parameters()
    out: list[Announcement] = []
    for item in sorted(raw, key=lambda x: x.get("round", 0) if isinstance(x.get("round"), int) else 0):
        where = f"the announcement of round {item.get('round')}"
        entry(item, ANNOUNCEMENT, where)
        r = item["round"]
        if not 1 <= r <= rounds or not item["values"]:
            raise ScenarioError(SCENARIO_UNREADABLE, where, f"an announcement names some values, in a round from 1 to {rounds}")
        if r + NOTICE_ROUNDS > rounds:
            raise ScenarioError(SCENARIO_UNREADABLE, where, f"it counts from round {r + NOTICE_ROUNDS}, after the file's"
                                                            f" last, {rounds}")
        now = {**rulebook, **in_force(changed, tuple(out), r)}
        for key, value in item["values"].items():
            checked_value(where, key, value, now, rulebook, during_run=True)
        values = {**now, **item["values"]}
        shares = [k for k, (group, _, _) in ADJUSTABLE.items() if group == "emission"]
        if sum(values[k] for k in shares) != MILLION:
            raise ScenarioError(IDENTITY_NOT_WHOLE, where, f"{', '.join(shares)} sum to {sum(values[k] for k in shares)},"
                                                           f" not {MILLION}")
        groups = sorted({ADJUSTABLE[k][0] for k in item["values"]}, key=GROUP_NUMBERS.get)
        for group in groups:
            if any(a.group == group and a.counts_from_round > r for a in out):
                raise ScenarioError(SCENARIO_UNREADABLE, where, f"the {group} group is still pending from an earlier"
                                                                " announcement")
            named = tuple((k, v) for k, v in item["values"].items() if ADJUSTABLE[k][0] == group)
            out.append(Announcement(r, group, tuple(group_values(group, values)), named, r + NOTICE_ROUNDS))
    return tuple(out)


def unowned(s: Scenario) -> Scenario:
    """The scenario as its participants decide from it: every owner taken out,
    so no strategy can read one, its own or another's."""
    import dataclasses
    return dataclasses.replace(s, **{k: tuple(dataclasses.replace(x, owner=None) for x in getattr(s, k))
                                     for k in ("orchestrators", "apps", "delegators")})


def owner(raw: dict, name: str) -> str | None:
    """An entry's `owner`: a name, as a participant's is (not empty, no /),
    that ties one actor's accounts together for the report. It is in no
    participant's view and changes nothing a run does. Every member of a
    counted entry has its entry's owner."""
    if "owner" not in raw:
        return None
    if not raw["owner"] or "/" in raw["owner"]:
        raise ScenarioError(SCENARIO_UNREADABLE, name, "an owner is a name: not empty, with no /")
    return raw["owner"]


def numbered(name: str, count: int) -> list[str]:
    """A counted entry's members: <name>-01 to <name>-<count>, as wide as count's digits, at least two."""
    width = max(2, len(str(count)))
    return [f"{name}-{i:0{width}d}" for i in range(1, count + 1)]


def members(items: list[dict], claim, counted: dict[str, list[str]], lists: tuple[str, ...] = (),
            offer_lists: tuple[str, ...] = ()) -> list[dict]:
    """Each orchestrator or app of the entries, as an entry of its own. An
    entry without `count` is one, as written. With `count = n` it is n
    members, <name>-01 to <name>-n, each with the entry's values, and its own
    name is claimed too, so no participant can take it; `counted` gets its
    members. A key of `lists` (or each offer's of `offer_lists`) may then be a
    list, all of one length from 1 to n: member i takes item (i - 1) mod length."""
    out = []
    for raw in items:
        found = [(raw, key) for key in lists if isinstance(raw.get(key), list)]
        if isinstance(raw.get("offers"), list):
            found += [(o, key) for o in raw["offers"] if isinstance(o, dict) for key in offer_lists
                      if isinstance(o.get(key), list)]
        if "count" not in raw and not found:
            out.append(raw)
            continue
        name = raw.get("name")
        if not isinstance(name, str):
            raise ScenarioError(SCENARIO_UNREADABLE, "an entry", "name is missing")
        if "count" not in raw:
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"{found[0][1]} is a list only in an entry with count")
        count = raw["count"]
        whole(count, name, "count", positive=True)
        lengths = {len(table[key]) for table, key in found}
        if found and (len(lengths) > 1 or not 1 <= lengths.pop() <= count):
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"its lists are of one length, from 1 to its count, {count}")
        claim(name)
        for i, member in enumerate(numbered(name, count)):
            values = {k: v for k, v in raw.items() if k != "count"}
            values["name"] = member
            for key in lists:
                if isinstance(raw.get(key), list):
                    values[key] = raw[key][i % len(raw[key])]
            if isinstance(raw.get("offers"), list):
                values["offers"] = [{k: v[i % len(v)] if k in offer_lists and isinstance(v, list) else v
                                     for k, v in o.items()} if isinstance(o, dict) else o for o in raw["offers"]]
            counted.setdefault(name, []).append(member)
            out.append(values)
    return out


@cache
def price_ceiling_micro_usdc() -> int:
    """The highest price a node may advertise: the deployment's max_fixed_price_usd,
    which its signers pay at most, in micro-USDC at its fixed rate of wei_per_usd
    (one unit of the chain's token to the micro-USDC)."""
    import json
    from fractions import Fraction
    try:
        manifest = json.loads((Path(__file__).resolve().parent.parent / "deployments" / DEPLOYMENT).read_text())
        return int(Fraction(manifest["signer_limits"]["max_fixed_price_usd"]) * int(manifest["price"]["wei_per_usd"]))
    except (OSError, ValueError, KeyError) as error:
        raise ScenarioError(SCENARIO_UNREADABLE, DEPLOYMENT, f"the deployment's price limit cannot be read: {error}") from None


def within_ceiling(name: str, offer: Offer) -> None:
    """An offer the deployment's signers would pay: its advertised price, P - 1,
    is at most the deployment's maximum price (price_ceiling_micro_usdc)."""
    ceiling = price_ceiling_micro_usdc()
    if offer.advertised_micro_usdc > ceiling:
        raise ScenarioError(VALUE_OUT_OF_RANGE, name, f"{offer.capability} at {offer.price_micro_usdc} advertises"
                            f" {offer.advertised_micro_usdc}, above the deployment's maximum price of {ceiling}")


def buyback(raw: dict) -> Buyback:
    """[buyback]: both reserves, each a whole number of at least one that fits
    the pool's 112 bits."""
    entry(raw, BUYBACK, "[buyback]")
    buys = raw.get("buys", "after_drain")
    known(buys, BUYS, "[buyback]", "way of buying")
    for key, unit in (("pool_usdc_micro_usdc", 1), ("pool_lpt", LPT_WEI)):
        if raw[key] * unit > UINT112:
            raise ScenarioError(VALUE_OUT_OF_RANGE, "[buyback]", f"{key} passes the pool's 112-bit reserve")
    return Buyback(raw["pool_usdc_micro_usdc"], raw["pool_lpt"], buys)


def on_face(price: int, face: int, name: str, capability: str) -> int:
    """k, when a price is k whole faces of the node's, 1 to MAX_FACES; else PRICE_NOT_ON_FACE."""
    faces, rest = divmod(price, face) if face else (0, 0)
    if rest or not 1 <= faces <= MAX_FACES:
        raise ScenarioError(PRICE_NOT_ON_FACE, name, f"{capability} at {price} is not 1 to {MAX_FACES} whole faces of {face}")
    return faces


def options(raw: dict, strategy: str) -> None:
    """A strategy's options are given with it and with no other strategy."""
    takes = OPTIONS.get(strategy, ())
    for option in {o for os_ in OPTIONS.values() for o in os_}:
        if option in raw and option not in takes:
            raise ScenarioError(UNKNOWN_FIELD, raw["name"], f"{option} is not an option of {strategy}")
        if option in takes and option not in raw:
            raise ScenarioError(SCENARIO_UNREADABLE, raw["name"], f"{strategy} needs {option}")
    for option in ("step_millionths", "reward_cut_millionths", "fee_kept_millionths"):
        if raw.get(option, 0) > MILLION:
            raise ScenarioError(SCENARIO_UNREADABLE, raw["name"], f"{option} is at most 1000000")
    if raw.get("cover_rounds", 0) > MOST_ROUNDS:
        raise ScenarioError(SCENARIO_UNREADABLE, raw["name"], f"cover_rounds is at most {MOST_ROUNDS}")


def delegator_options(raw: dict, takes: dict) -> tuple[tuple[str, int | str], ...]:
    """A delegator entry's options: each its strategy takes (`takes`,
    strategies.STRATEGIES'), the entry's value in its range or among its
    names, else its default; one with no default is required. A key another
    delegator strategy takes is not given with this one, whatever its value:
    that is refused before any value is read."""
    import strategies
    name, strategy = raw["name"], raw["strategy"]
    for key in raw:
        if key not in takes and any(key in x.options for x in strategies.STRATEGIES.values()):
            raise ScenarioError(UNKNOWN_FIELD, name, f"{key} is not an option of {strategy}")
    chosen = []
    for key, option in takes.items():
        if key not in raw:
            if option.default is None:
                raise ScenarioError(SCENARIO_UNREADABLE, name, f"{strategy} needs {key}")
            chosen.append((key, option.default))
            continue
        value = raw[key]
        if option.kind is int:
            whole(value, name, key, positive=option.least >= 1)
            if option.most is not None and value > option.most:
                raise ScenarioError(SCENARIO_UNREADABLE, name, f"{key} is at most {option.most}")
        elif not isinstance(value, str):
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"{key} is not a str")
        else:
            known(value, option.among, name, key)
        chosen.append((key, value))
    return tuple(chosen)


def validator_options(raw: dict, validator: str | None) -> None:
    """A validator strategy's options are given with it and no other: each
    required one present, and none of another strategy's, nor on a node with
    no validator role."""
    required, optional = VALIDATOR_OPTIONS.get(validator, ((), ()))
    for option in {o for r, p in VALIDATOR_OPTIONS.values() for o in (*r, *p)}:
        if option in raw and option not in (*required, *optional):
            raise ScenarioError(UNKNOWN_FIELD, raw["name"], f"{option} is not an option of validator {validator}"
                                if validator else f"{option} is an option of a validator role, and this node has none")
        if option in required and option not in raw:
            raise ScenarioError(SCENARIO_UNREADABLE, raw["name"], f"validator {validator} needs {option}")


def rulebook_parameters() -> dict[str, int]:
    """The shared examples' parameters: the rulebook's deployment values, by name."""
    import json
    import figures  # names the rulebook the record's figures are read under
    try:
        values = json.loads((figures.ROOT / "vectors" / f"{figures.RULEBOOK}.json").read_text())["parameters"]
    except (OSError, ValueError, KeyError) as error:
        raise ScenarioError(SCENARIO_UNREADABLE, "[deployment]", f"the shared examples cannot be read: {error}") from None
    return {k: int(v) for k, v in values.items()}


def deployment(raw: dict) -> dict[str, int]:
    """[deployment]: each changed parameter, checked as R-25 checks an
    announcement. The default is the rulebook's; a value equal to it is no change."""
    if not raw:
        return {}
    rulebook = rulebook_parameters()
    where = "[deployment]"
    for key, value in raw.items():
        checked_value(where, key, value, rulebook, rulebook)
    values = {**rulebook, **raw}
    if sum(values[k] for k in CUTS) > MILLION:  # R-25 names a value out of range before an identity
        raise ScenarioError(VALUE_OUT_OF_RANGE, where, f"{' and '.join(CUTS)} sum to {sum(values[k] for k in CUTS)},"
                                                       f" above {MILLION}")
    shares = [k for k, (group, _, _) in ADJUSTABLE.items() if group == "emission"]
    if sum(values[k] for k in shares) != MILLION:
        raise ScenarioError(IDENTITY_NOT_WHOLE, where, f"{', '.join(shares)} sum to {sum(values[k] for k in shares)},"
                                                       f" not {MILLION}")
    return {k: v for k, v in raw.items() if v != rulebook[k]}


def announcements(changed: dict[str, int]) -> list[tuple[str, list[int]]]:
    """The authority's announcements that put the changed values in force: one
    per group, with all its values in R-25's order, the rulebook's for the rest."""
    if not changed:
        return []
    values = {**rulebook_parameters(), **changed}
    out = []
    for group in dict.fromkeys(ADJUSTABLE[k][0] for k in changed):
        if group == "fee":
            out.append((group, [values["node_cut_millionths"], MILLION - values["node_cut_millionths"]]))
        else:
            out.append((group, [values[k] for k, (g, _, _) in ADJUSTABLE.items() if g == group]))
    return out


def demand(table: dict, capabilities: dict, name: str, what: str) -> None:
    """A demand table: base jobs a round, each of a capability the file has."""
    for capability, base in table.items():
        known(capability, capabilities, name, "capability")
        whole(base, name, f"{what}.{capability}", positive=False)


def valid(name: str) -> None:
    if not name or "/" in name:
        raise ScenarioError(SCENARIO_UNREADABLE, name or "an entry", "a name is not empty and holds no /")


def table_list(top: dict, key: str) -> list[dict]:
    items = top.get(key, [])
    for item in items:
        if not isinstance(item, dict):
            raise ScenarioError(SCENARIO_UNREADABLE, key, f"each of {key} is a table")
    return items


def entry(raw: dict, keys: dict, name, required=None) -> None:
    """Refuse an unknown key, a missing one, and a value of the wrong kind."""
    name = name if isinstance(name, str) else "an entry"
    for key in raw:
        if key not in keys:
            raise ScenarioError(UNKNOWN_FIELD, name, f"{key} is not a key of this entry")
    for key in required if required is not None else [k for k in keys if k not in OPTIONAL]:
        if key not in raw:
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"{key} is missing")
    for key, value in raw.items():
        if keys[key] is int:
            whole(value, name, key, positive=key in POSITIVE)
        elif not isinstance(value, keys[key]):
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"{key} is not a {keys[key].__name__}")


def whole(value, name: str, key: str, positive: bool) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < (1 if positive else 0):
        least = "one" if positive else "zero"
        raise ScenarioError(SCENARIO_UNREADABLE, name, f"{key} is a whole number of at least {least}")


def known(value: str, among, name: str, what: str) -> None:
    if value not in among:
        raise ScenarioError(UNKNOWN_NAME, name, f"no {what} is named {value}")
