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

LPT_WEI = 10**18
MILLION = 10**6
MAX_FACES = 100  # a price is 1 to 100 whole faces of its node
ONE_AFTER_ANOTHER, AT_ONCE = "one_after_another", "at_once"  # an app's `send`
STAY = "stay_with_last"  # the route whose option, first_route, names another route
# Each strategy's options: keys of its entry that no other strategy takes, each required.
OPTIONS = {"wander": ("chance_millionths",), "follow_fees": ("fee_rounds",)}

# [deployment]: the parameters a scenario may change, by their shared-examples
# names, with R-25's group and range for each. A changed value comes into force
# by the authority's announcement, before the file's round 1. A group named in
# part takes the rulebook's values for the rest. R-25 lets the schedule (group 3)
# and the buyback groups (8 to 10) change too; the simulator does not change
# them, and refuses them UNKNOWN_NAME.
MOST_ROUNDS = 840
ADJUSTABLE = {
    "node_cut_millionths": ("fee", 0, MILLION),
    "node_emission_share_millionths": ("emission", 0, MILLION),
    "validator_emission_share_millionths": ("emission", 0, MILLION),
    "treasury_emission_share_millionths": ("emission", 0, MILLION),
    "reward_delay_rounds": ("reward-delay", 1, MOST_ROUNDS),
    "validator_set_size": ("set-size", None, 33),  # from the size in force
    "unbonding_period_rounds": ("unbonding", 1, MOST_ROUNDS),
}
NOT_TAKEN = ("emission_half_life_rounds", "buyback_burn_ppm", "buyback_treasury_ppm", "buyback_validator_ppm",
             "buyback_twap_seconds", "buyback_max_slippage_ppm", "buyback_every_rounds")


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
    offers: tuple[Offer, ...]
    strategy: str = "hold"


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
    chance_millionths: int = 0  # wander's chance of moving, a round
    fee_rounds: int = 0  # follow_fees: the ended rounds whose fees it sums


@dataclass(frozen=True)
class Buyback:
    """[buyback]: the reserves the test pool is seeded with, a stand-in price
    and depth: pool_usdc_micro_usdc / pool_lpt micro-USDC per LPT."""
    pool_usdc_micro_usdc: int
    pool_lpt: int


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
       "buyback": dict}
TOP_REQUIRED = ("name", "seed", "rounds", "capabilities")
CAPABILITY = {"runner": str, "hold_ms": int}
ORCHESTRATOR = {"name": str, "self_stake_lpt": int, "offers": list, "ticket_face_micro_usdc": int, "strategy": str}
OFFER = {"capability": str, "price_micro_usdc": int, "capacity": int, "cost_micro_usdc": int}
APP = {"name": str, "budget_micro_usdc": int, "route": str, "demand": dict, "vary_millionths": int,
       "demand_from": list, "send": str, "first_route": str}
STEP = {"round": int, "demand": dict}
BUYBACK = {"pool_usdc_micro_usdc": int, "pool_lpt": int}
UINT112 = 2**112 - 1  # the pool's reserves are v2's 112-bit numbers
DELEGATOR = {"name": str, "count": int, "lpt": int, "strategy": str, "start_on": str, "chance_millionths": int,
             "fee_rounds": int}
OPTIONAL = {"ticket_face_micro_usdc", "vary_millionths", "count", "demand_from", "strategy", "chance_millionths",
            "fee_rounds", "hold_ms", "send", "first_route"}
# Whole numbers that must be at least one; every other whole number is at least zero.
POSITIVE = {"rounds", "capacity", "ticket_face_micro_usdc", "count", "fee_rounds", "pool_usdc_micro_usdc", "pool_lpt"}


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
    for raw in table_list(top, "orchestrators"):
        entry(raw, ORCHESTRATOR, raw.get("name"), required=("name", "self_stake_lpt", "offers"))
        name = claim(raw["name"])
        offers = []
        for item in raw["offers"]:
            if not isinstance(item, dict):
                raise ScenarioError(SCENARIO_UNREADABLE, name, "an offer is a table")
            entry(item, OFFER, name)
            known(item["capability"], capabilities, name, "capability")
            if any(o["capability"] == item["capability"] for o in offers):
                raise ScenarioError(DUPLICATE_NAME, name, f"two offers for {item['capability']}")
            offers.append(item)
        if not offers:
            raise ScenarioError(SCENARIO_UNREADABLE, name, "a node offers at least one capability")
        face = raw.get("ticket_face_micro_usdc", min(o["price_micro_usdc"] for o in offers))
        checked = []
        for o in offers:
            faces, rest = divmod(o["price_micro_usdc"], face) if face else (0, 0)
            if rest or not 1 <= faces <= MAX_FACES:
                raise ScenarioError(PRICE_NOT_ON_FACE, name, f"{o['capability']} at {o['price_micro_usdc']} is not"
                                    f" 1 to {MAX_FACES} whole faces of {face}")
            checked.append(Offer(o["capability"], o["price_micro_usdc"], o["capacity"], o["cost_micro_usdc"], faces))
        strategy = raw.get("strategy", "hold")
        known(strategy, strategies.ORCHESTRATOR_STRATEGIES, name, "orchestrator strategy")
        orchestrators.append(Orchestrator(name, raw["self_stake_lpt"], face, tuple(checked), strategy))

    apps = []
    for raw in table_list(top, "apps"):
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
        apps.append(App(name, raw["budget_micro_usdc"], raw["route"], dict(raw["demand"]), vary, tuple(steps), send,
                        raw.get("first_route")))

    nodes = [o.name for o in orchestrators]
    delegators = []
    for raw in table_list(top, "delegators"):
        entry(raw, DELEGATOR, raw.get("name"), required=("name", "lpt", "strategy", "start_on"))
        known(raw["strategy"], strategies.STRATEGIES, raw["name"], "strategy")
        known(raw["start_on"], nodes, raw["name"], "node")
        options(raw, raw["strategy"])
        count = raw.get("count")
        valid(raw["name"])
        if count is None:
            expanded = [raw["name"]]
        else:
            width = max(2, len(str(count)))
            expanded = [f"{raw['name']}-{i:0{width}d}" for i in range(1, count + 1)]
        for name in expanded:
            delegators.append(Delegator(claim(name), raw["lpt"], raw["strategy"], raw["start_on"],
                                        raw.get("chance_millionths", 0), raw.get("fee_rounds", 0)))

    return Scenario(top["name"], top["seed"], top["rounds"], capabilities,
                    tuple(orchestrators), tuple(apps), tuple(delegators), deployment(top.get("deployment", {})),
                    buyback(top["buyback"]) if "buyback" in top else None, hold_ms)


def buyback(raw: dict) -> Buyback:
    """[buyback]: both reserves, each a whole number of at least one that fits
    the pool's 112 bits."""
    entry(raw, BUYBACK, "[buyback]")
    for key, unit in (("pool_usdc_micro_usdc", 1), ("pool_lpt", LPT_WEI)):
        if raw[key] * unit > UINT112:
            raise ScenarioError(VALUE_OUT_OF_RANGE, "[buyback]", f"{key} passes the pool's 112-bit reserve")
    return Buyback(raw["pool_usdc_micro_usdc"], raw["pool_lpt"])


def options(raw: dict, strategy: str) -> None:
    """A strategy's options are given with it and with no other strategy."""
    takes = OPTIONS.get(strategy, ())
    for option in {o for os_ in OPTIONS.values() for o in os_}:
        if option in raw and option not in takes:
            raise ScenarioError(UNKNOWN_FIELD, raw["name"], f"{option} is not an option of {strategy}")
        if option in takes and option not in raw:
            raise ScenarioError(SCENARIO_UNREADABLE, raw["name"], f"{strategy} needs {option}")
    if raw.get("chance_millionths", 0) > MILLION:
        raise ScenarioError(SCENARIO_UNREADABLE, raw["name"], "chance_millionths is at most 1000000")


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
        if key not in rulebook:
            raise ScenarioError(UNKNOWN_FIELD, where, f"{key} is not a parameter of the shared examples")
        if not isinstance(value, int) or isinstance(value, bool):
            raise ScenarioError(SCENARIO_UNREADABLE, where, f"{key} is a whole number")
        if key in NOT_TAKEN:
            raise ScenarioError(UNKNOWN_NAME, where, f"the simulator does not change {key}")
        if key not in ADJUSTABLE:
            raise ScenarioError(NOT_ADJUSTABLE, where, f"{key} has no group of R-25: it is fixed at deployment")
        _, least, most = ADJUSTABLE[key]
        least = rulebook[key] if least is None else least
        if not least <= value <= most:
            raise ScenarioError(VALUE_OUT_OF_RANGE, where, f"{key} is {least} to {most}")
    values = {**rulebook, **raw}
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
