"""Independent integer implementation of rulebook october-main-text-v7.

LPT replay models round-start stake/cuts, bonding, transfers, unbonding,
claims, minting and holder pots. It rejects overspending as invalid input.
Earning round zero gets NO_SUCH_ROUND; unregistered self-claims and self-cuts
get NOT_REGISTERED. Simultaneous refusals follow the rulebook units
section; only a withdrawal that is both ALREADY_CLAIMED and
NOT_CLAIMED remains an input error among simultaneous LPT refusals.

From v3, Settings holds R-25's announced changes and the R-05 schedule
triple, and Operators holds R-26's operator keys. Without an announcement or
a rotation they give every v0 to v2 case the deployment's values.

From v4, buyback() replays R-16: jobs add R-03's network share, a test pool
keeps v2's cumulative price, and the Buyback pokes and buys against it.

Only parameters and inputs enter these functions; expected vector outputs do not.
Amounts returned by calculate() are Python integers in the rulebook's units.
"""
from copy import deepcopy

from dataclasses import dataclass, replace
from functools import cache


MILLION = 1_000_000


def integer(value: str) -> int:
    """Read the vectors' unsigned decimal strings without rounding or coercion."""
    if not isinstance(value, str) or not value or not (value.isascii() and value.isdecimal()):
        raise ValueError(f"expected an unsigned decimal string, got {value!r}")
    return int(value)


def boolean(value: bool) -> bool:
    if type(value) is not bool:
        raise ValueError(f"expected a boolean, got {value!r}")
    return value


def network_share_held(ledger, node, amount):
    """R-03: hold the network's part of redeemed fees."""
    ledger.network += amount


def burn_share_placed(taken, ledger=None, spent=0, held=0, record=None):
    """R-16 rule 7 and R-28 rule 1: burn the designated share."""
    return taken


RULE_STEPS = {
    "network-share-held": ("R-03", network_share_held),
    "burn-share-placed": ("R-16, R-28", burn_share_placed),
}


class RuleSet:
    """The rulebook, optionally with one locally named candidate's steps."""

    def __init__(self, candidate=None):
        self.candidate = candidate
        self.steps = {name: function for name, (_, function) in RULE_STEPS.items()}
        if candidate is not None:
            import re
            import importlib.util
            from pathlib import Path
            if not isinstance(candidate, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", candidate):
                raise ValueError("invalid candidate name")
            path = Path(__file__).resolve().parent / "candidates" / (candidate + ".py")
            spec = importlib.util.spec_from_file_location("calculator_candidate", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            unknown = module.STEPS.keys() - self.steps.keys()
            if unknown:
                raise ValueError("UNKNOWN_CANDIDATE_STEP: " + ", ".join(sorted(unknown)))
            self.steps.update(module.STEPS)

    def call(self, name, *args, **kwargs):
        return self.steps[name](*args, **kwargs)


@dataclass(frozen=True)
class Parameters:
    emission_base_wei: int
    emission_half_life_rounds: int
    reward_delay_rounds: int
    node_cut_millionths: int
    node_emission_share_millionths: int
    validator_emission_share_millionths: int
    treasury_emission_share_millionths: int

    round_length_blocks: int = 50
    ticket_validity_rounds: int = 2
    release_wait_rounds: int = 3
    claim_window_rounds: int | None = None
    unbonding_period_rounds: int = 21
    default_fee_share_millionths: int = MILLION
    default_reward_cut_millionths: int = 0
    validator_set_size: int = 3
    notice_rounds: int = 7
    buyback_burn_ppm: int = MILLION
    buyback_treasury_ppm: int = 0
    buyback_validator_ppm: int = 0
    buyback_twap_seconds: int = 3600
    buyback_max_slippage_ppm: int = 10_000
    buyback_every_rounds: int = 1
    bought_rewards: bool = False
    rule_set: RuleSet = RuleSet()
    parameter_groups: int = 10

    @classmethod
    def from_strings(cls, values: dict, *, parameter_groups: int = 10) -> "Parameters":
        parameters = cls(**{key: integer(value) for key, value in values.items()},
                         parameter_groups=parameter_groups)
        if parameters.emission_half_life_rounds == 0:
            raise ValueError("emission half-life must be positive")
        return parameters


@dataclass(frozen=True)
class Node:
    name: str
    fees: int
    stake: int
    score: int


def read_nodes(inputs: dict) -> list[Node]:
    nodes = [Node(n["node"], integer(n["fees_micro_usdc"]),
                  integer(n["stake_wei"]), integer(n["score"]))
             for n in inputs["nodes"]]
    if len({node.name for node in nodes}) != len(nodes):
        raise ValueError("duplicate node in earning round")
    return nodes


@cache
def ceiling(base: int, half_life: int, round_number: int) -> int:
    """R-05: largest c with c**half_life * 2**round_number <= base**half_life."""
    if base < 0 or half_life <= 0 or round_number < 0:
        raise ValueError("ceiling needs nonnegative base/round and positive half-life")
    halvings, residue = divmod(round_number, half_life)
    if halvings >= base.bit_length():
        return 0
    # R-05 permits computing one residue, then shifting by whole half-lives.
    # For integer c**half_life, comparison with this floored target is exact.
    target = (base ** half_life) >> residue
    low, high = 0, base + 1
    # Decimal arithmetic only proposes a bracket; integer predicates prove it.
    # Any unsuitable estimate leaves the original full search intact.
    from decimal import Decimal, DecimalException, localcontext
    try:
        with localcontext() as ctx:
            ctx.prec = max(40, base.bit_length() // 3 + 12)
            estimate = int(Decimal(base) * Decimal(2) ** (-Decimal(residue) / half_life))
        lower, upper = max(0, estimate - 1), min(base + 1, estimate + 2)
        if (lower < upper and lower ** half_life <= target and
                upper ** half_life > target):
            low, high = lower, upper
    except (DecimalException, ValueError, OverflowError):
        pass
    while high - low > 1:
        middle = (low + high) // 2
        if middle ** half_life <= target:
            low = middle
        else:
            high = middle
    return low >> halvings


def emission(parameters: Parameters, round_number: int) -> int:
    return ceiling(parameters.emission_base_wei,
                   parameters.emission_half_life_rounds, round_number)


GROUPS = {1: "FEE", 2: "EMISSION", 3: "SCHEDULE", 4: "REWARD_DELAY",
          5: "VALIDATOR_SET_SIZE", 6: "SCORE_SOURCE", 7: "UNBONDING",
          8: "BUYBACK_CUTS", 9: "BUYBACK_VALUES", 10: "BUYBACK_EXECUTOR"}
STEPS = 840          # R-05: positions are 840ths of the deployment's half-life
LARGEST_DROP = 840   # one announcement drops at most one halving
LONGEST = 840        # reward delay, unbonding and a buy interval
LARGEST_SET = 33     # validator seat limit
ADDRESS_VALUES = {(6, 0), (9, 0), (10, 0)}


class Settings:
    """R-25: announced changes per group, and R-05's schedule triple.

    Each group keeps (counts_from, values) entries in order. The deployment's
    entry counts from round 0. An entry counting after the current round is
    the group's one pending change. Values are integers, or names for the
    score source and the pool.
    """

    def __init__(self, parameters: Parameters, authority=None, addresses=None):
        p = parameters
        if p.emission_half_life_rounds <= 0 or STEPS % p.emission_half_life_rounds:
            raise ValueError("the deployment's half-life must divide 840")
        self.p, self.authority = p, authority
        self.groups = {g for g in GROUPS if g <= p.parameter_groups}
        self.addresses = {"Scores": {"code": True}, "Buyback": {"code": True},
                          "Pool": {"code": True, "pinned_pool_code": True,
                                   "token0": "MockUSDC", "token1": "TestLPT"},
                          **(addresses or {})}
        deployment = {
            1: (p.node_cut_millionths, MILLION - p.node_cut_millionths),
            2: (p.node_emission_share_millionths, p.validator_emission_share_millionths,
                p.treasury_emission_share_millionths),
            3: (0, p.emission_half_life_rounds, 1),
            4: (p.reward_delay_rounds,),
            5: (p.validator_set_size,),
            6: ("Scores",),
            7: (p.unbonding_period_rounds,),
            8: (p.buyback_burn_ppm, p.buyback_treasury_ppm, p.buyback_validator_ppm),
            9: ("Pool", p.buyback_twap_seconds, p.buyback_max_slippage_ppm,
                p.buyback_every_rounds),
        }
        if 10 in self.groups:
            deployment[10] = ("Buyback",)
        self.history = {g: [(0, values)] for g, values in deployment.items()}

    def values_at(self, group: int, round_number: int) -> tuple:
        """The last change counting at or before the round."""
        return [v for counts_from, v in self.history[group] if counts_from <= round_number][-1]

    def pending(self, group: int, now: int):
        last = self.history[group][-1]
        return last if last[0] > now else None

    def position(self, round_number: int) -> int:
        """R-05: position + (R - start) x 840 / half-life, a whole number."""
        position, half_life, start = self.values_at(3, round_number)
        steps = (round_number - start) * STEPS
        if steps % half_life or position * half_life + steps < 0:
            raise ValueError(f"round {round_number} has no schedule position")
        return position + steps // half_life

    def ceiling_at(self, round_number: int) -> int:
        """C(R) of an on-chain round R: the deployment's ceiling at R's position."""
        return ceiling(self.p.emission_base_wei, STEPS, self.position(round_number))

    def for_round(self, round_number: int) -> Parameters:
        """The values a round reads, as the v2 parameter names hold them."""
        emission_shares = self.values_at(2, round_number)
        return replace(self.p,
                       node_cut_millionths=self.values_at(1, round_number)[0],
                       node_emission_share_millionths=emission_shares[0],
                       validator_emission_share_millionths=emission_shares[1],
                       treasury_emission_share_millionths=emission_shares[2],
                       reward_delay_rounds=self.values_at(4, round_number)[0],
                       validator_set_size=self.values_at(5, round_number)[0],
                       unbonding_period_rounds=self.values_at(7, round_number)[0])

    def read(self, group: int, raw: list) -> tuple:
        values = []
        for index, value in enumerate(raw):
            values.append(value if (group, index) in ADDRESS_VALUES else integer(value))
        return tuple(values)

    def refusal(self, caller, group: int, values: tuple, now: int):
        """R-25's checks in the units section's order; None when none applies."""
        if caller != self.authority:
            return "NOT_AUTHORIZED"
        if group not in self.groups:
            return "NOT_ADJUSTABLE"
        in_force = self.values_at(group, now)
        if group == 3 and len(values) == 2 and values[1] > in_force[1]:
            return "SCHEDULE_RAISED"
        counts = {1: 2, 2: 3, 3: 2, 4: 1, 5: 1, 6: 1, 7: 1, 8: 3, 9: 4, 10: 1}
        if len(values) != counts[group]:
            return "VALUE_OUT_OF_RANGE"
        if group in (1, 2) and any(v > MILLION for v in values):
            return "VALUE_OUT_OF_RANGE"
        if group == 3:
            drop, half_life = values
            if drop > LARGEST_DROP or half_life == 0 or STEPS % half_life:
                return "VALUE_OUT_OF_RANGE"
        if group in (4, 7) and not 1 <= values[0] <= LONGEST:
            return "VALUE_OUT_OF_RANGE"
        if group == 5 and not in_force[0] <= values[0] <= LARGEST_SET:
            return "VALUE_OUT_OF_RANGE"
        if group in (6, 10) and not self.addresses.get(values[0], {}).get("code", False):
            return "VALUE_OUT_OF_RANGE"
        if group == 8 and ((not self.p.bought_rewards and values != (MILLION, 0, 0)) or any(v > MILLION for v in values) or sum(values[1:]) > MILLION):
            return "VALUE_OUT_OF_RANGE"
        if group == 9:
            _, twap, slippage, every = values
            if (not 1_800 <= twap <= 7_200 or not 5_000 <= slippage <= 50_000
                    or not 1 <= every <= LONGEST):
                return "VALUE_OUT_OF_RANGE"
        if group in (1, 2) and sum(values) != MILLION:
            return "IDENTITY_NOT_WHOLE"
        if group == 9:
            executor = "Buyback"
            if 10 in self.groups:
                pending = self.pending(10, now)
                executor = pending[1][0] if pending else self.values_at(10, now)[0]
            if not self.accepts_pool(executor, values[0]):
                return "POOL_INVALID"
        return None

    def accepts_pool(self, executor, name):
        """Shared examples: Buyback's pool design or another executor's list."""
        if executor == "Buyback":
            pool = self.addresses.get(name, {})
            return (pool.get("pinned_pool_code", False)
                    and {pool.get("token0"), pool.get("token1")} == {"MockUSDC", "TestLPT"})
        return name in self.addresses.get(executor, {}).get("accepts", [])

    def announce(self, caller, group: int, raw: list, now: int):
        """Returns (code, None) or (None, counts_from)."""
        values = self.read(group, raw) if group in self.groups else tuple(raw)
        code = self.refusal(caller, group, values, now)
        if code:
            return code, None
        counts_from = now + self.p.notice_rounds
        if self.pending(group, now):
            self.history[group].pop()
        if group == 3:
            # With the pending change gone, the triple in force at E - 1 is
            # the one in force now, so a replaced change never moves q.
            before = counts_from - 1
            values = (self.position(before) + values[0], values[1], before)
        self.history[group].append((counts_from, values))
        return None, counts_from

    def withdraw(self, caller, group: int, now: int):
        if caller != self.authority:
            return "NOT_AUTHORIZED"
        if group not in self.groups:
            return "NOT_ADJUSTABLE"
        if not self.pending(group, now):
            return "NOTHING_PENDING"
        self.history[group].pop()
        return None


class Operators:
    """R-26: one operator key per node, its own address until rotated."""

    def __init__(self):
        self.operator, self.proposed = {}, {}

    def of(self, node):
        return self.operator.get(node, node)

    def may_act(self, caller, node) -> bool:
        return caller == self.of(node)

    def propose(self, caller, node, proposed, registered: bool):
        if not self.may_act(caller, node):
            return "NOT_AUTHORIZED"
        if not registered:
            return "NOT_REGISTERED"
        if proposed == "zero":
            return "OPERATOR_INVALID"
        if proposed == self.of(node):
            self.proposed.pop(node, None)
        else:
            self.proposed[node] = proposed
        return None

    def accept(self, caller, node):
        if node not in self.proposed or self.proposed[node] != caller:
            return "NOT_AUTHORIZED"
        self.operator[node] = self.proposed.pop(node)
        return None


def fixed_shares(parameters: Parameters, cap: int) -> dict:
    """R-07, R-10: each non-node share has its own single floor division."""
    return {
        "validators_wei": cap * parameters.validator_emission_share_millionths // MILLION,
        "treasury_wei": cap * parameters.treasury_emission_share_millionths // MILLION,
    }


def reward(parameters: Parameters, cap: int, node: Node,
           total_fees: int, total_stake: int, score: int) -> int:
    """R-08, R-19: compare exact shares, then floor the complete product once."""
    if not 0 <= score <= MILLION:
        raise ValueError("reward score must be between 0 and 1000000")
    if total_fees == 0 or total_stake == 0:
        return 0
    if node.fees * total_stake <= node.stake * total_fees:
        numerator, denominator = node.fees, total_fees
    else:
        numerator, denominator = node.stake, total_stake
    return (cap * parameters.node_emission_share_millionths * numerator * score
            // (MILLION * denominator * MILLION))


def fee_kept_and_pot(half, kept_millionths):
    """R-24: floor the kept amount; its remainder belongs to the pot."""
    kept = half * kept_millionths // MILLION
    return kept, half - kept


def fee_split(inputs, parameters):
    """R-03/R-24: split the gross fee, then the node half and holder pot."""
    if set(inputs) != {"gross_micro_usdc", "kept_millionths", "bonds_wei"}:
        raise ValueError("fee-split input keys")
    gross = integer(inputs["gross_micro_usdc"])
    kept = integer(inputs["kept_millionths"])
    if kept > MILLION:
        raise ValueError("CUT_OUT_OF_RANGE")
    bonds = {h: integer(b) for h, b in inputs["bonds_wei"].items()}
    node = gross * parameters.node_cut_millionths // MILLION
    payout, pot = fee_kept_and_pot(node, kept)
    stake = sum(bonds.values())
    parts = {h: pot * b // stake if b else 0 for h, b in bonds.items()}
    released = pot if not stake else 0
    return dict(network_micro_usdc=gross - node, node_micro_usdc=node,
                payout_micro_usdc=payout, pot_micro_usdc=pot,
                parts_micro_usdc=parts, released_micro_usdc=released,
                left_micro_usdc=pot - sum(parts.values()) - released)


def calculate(kind: str, inputs: dict, parameters: Parameters,
              rounds: dict[str, dict]) -> dict:
    """Calculate one case using only inputs; rounds maps IDs to earning inputs.

    A ceiling returns both its ceiling and fixed shares. A round returns total
    minting only when all scores are full, as specified by the round case format.
    A claim is a stateless calculation against the supplied already-paid flag.
    """
    if kind == "fee-split":
        return fee_split(inputs, parameters)

    if kind == "validators":
        return validators(inputs, parameters)

    if kind == "split":
        return split(integer(inputs["paid_wei"]), inputs)

    if kind == "validator-pay":
        return validator_pay(inputs, parameters, emission(parameters, integer(inputs["round"])))

    if kind == "parameters":
        return parameter_steps(inputs, parameters)

    if kind == "score":
        return {"score": median_score(inputs["members"], inputs["votes"])}

    if kind == "ledger":
        return ledger(inputs, parameters)

    if kind == "upgrades":
        return upgrades(inputs)

    if kind == "buyback":
        return buyback(inputs, parameters)

    if kind == "settlement":
        gross = integer(inputs["gross_micro_usdc"])
        if not boolean(inputs["payee_registered"]):
            return {"code": "NOT_REGISTERED"}
        node = gross * parameters.node_cut_millionths // MILLION
        return {"node_micro_usdc": node, "network_micro_usdc": gross - node,
                "recognized_micro_usdc": gross}

    if kind == "ceiling":
        cap = emission(parameters, integer(inputs["round"]))
        return {"ceiling_wei": cap, **fixed_shares(parameters, cap)}

    if kind == "round":
        nodes = read_nodes(inputs)
        cap = emission(parameters, integer(inputs["round"]))
        total_fees = sum(node.fees for node in nodes)
        total_stake = sum(node.stake for node in nodes)
        paid = {node.name: reward(parameters, cap, node, total_fees, total_stake, node.score)
                for node in nodes}
        result = {"paid_wei": paid, **fixed_shares(parameters, cap)}
        if all(node.score == MILLION for node in nodes):
            result["minted_wei"] = (sum(paid.values()) + result["validators_wei"]
                                    + result["treasury_wei"])
        return result

    if kind == "claim":
        earned = rounds[inputs["earned_in"]]
        return claim(inputs, earned, parameters,
                     lambda: emission(parameters, integer(earned["round"])))

    raise ValueError(f"unknown case kind: {kind!r}")


def validator_pay(inputs: dict, parameters: Parameters, cap: int) -> dict:
    """R-14: each member's pay by stake; the remainder goes to the treasury."""
    stakes = {m["node"]: integer(m["stake_wei"]) for m in inputs["members"]}
    if len(stakes) != len(inputs["members"]):
        raise ValueError("duplicate member")
    total = sum(stakes.values())
    paid = {m: cap * parameters.validator_emission_share_millionths * stake
            // (MILLION * total) if total else 0 for m, stake in stakes.items()}
    result = {"paid_wei": paid,
              "to_treasury_wei": fixed_shares(parameters, cap)["validators_wei"] - sum(paid.values())}
    if "splits" in inputs:
        for m, details in inputs["splits"].items():
            if sum(integer(b) for b in details["bonds_wei"].values()) != stakes[m]:
                raise ValueError("bonds must sum to member stake")
        result["splits"] = {m: split(paid[m], details) for m, details in inputs["splits"].items()}
    return result


def claim(inputs: dict, earned: dict, parameters: Parameters, cap, context=None) -> dict:
    """R-12: one claim against its earning round's inputs; cap() is its ceiling."""
    earning_round = integer(earned["round"])
    claim_round = integer(inputs["claim_round"])
    score = integer(inputs["score"])
    already_paid = boolean(inputs["already_paid"])
    refusals = []
    if claim_round < earning_round + parameters.reward_delay_rounds:
        refusals.append("CLAIM_TOO_EARLY")
    if (parameters.claim_window_rounds is not None and
            claim_round > earning_round + parameters.reward_delay_rounds + parameters.claim_window_rounds):
        refusals.append("CLAIM_EXPIRED")
    if already_paid:
        refusals.append("ALREADY_CLAIMED")
    if score > MILLION:
        refusals.append("SCORE_OUT_OF_RANGE")
    if len(refusals) > 1 and parameters.claim_window_rounds is None:
        raise ValueError("R-12 does not order simultaneous refusals: " + ", ".join(refusals))
    if refusals:
        return {"code": refusals[0]}
    if context is not None:
        nodes, fees, stake = context
        if inputs["node"] not in nodes:
            raise ValueError("claim node is absent from earning round")
        return {"paid_wei": reward(parameters, cap(), nodes[inputs["node"]], fees, stake, score)}
    nodes = read_nodes(earned)
    matching = [node for node in nodes if node.name == inputs["node"]]
    if len(matching) != 1:
        raise ValueError("claim node is absent from earning round")
    return {"paid_wei": reward(parameters, cap(), matching[0], sum(n.fees for n in nodes),
                               sum(n.stake for n in nodes), score)}


def parameter_steps(inputs: dict, parameters: Parameters) -> dict:
    """R-25 and R-05: announce, withdraw and read Parameters, step by step."""
    settings = Settings(parameters, inputs["authority"], inputs.get("addresses"))
    announced, observed, refused = [], [], []
    previous = 0
    for s in inputs["steps"]:
        now = integer(s["round"])
        if now < previous:
            raise ValueError("parameter rounds decrease")
        previous = now
        group = integer(s["group"])
        code = None
        if s["action"] == "announce":
            code, counts_from = settings.announce(s["caller"], group, s["values"], now)
            if not code:
                announced.append({"step": s["step"], "counts_from": counts_from})
        elif s["action"] == "withdraw":
            code = settings.withdraw(s["caller"], group, now)
        elif s["action"] == "observe":
            at = integer(s["at_round"])
            shown = {"step": s["step"], "values": list(settings.values_at(group, at))}
            if group == 3:
                shown["ceiling_wei"] = settings.ceiling_at(at)
            observed.append(shown)
        elif s["action"] == "observe_pending":
            entry = settings.pending(group, now)
            observed.append({"step": s["step"],
                             "values": list(entry[1]) if entry else [],
                             "counts_from": entry[0] if entry else 0})
        else:
            raise ValueError(f"unknown parameters action: {s['action']!r}")
        if code:
            refused.append({"step": s["step"], "code": code})
    return {"announced": announced, "observed": observed, "refused": refused}


class Ledger:
    """Independent ledger that accepts steps in nondecreasing round order."""

    def __init__(self, inputs: dict, parameters: Parameters):
        inputs = dict(inputs)
        inputs.setdefault("steps", [])
        self.parameters = parameters
        self.settings = Settings(parameters, inputs.get("authority"), inputs.get("addresses"))
        self.operators = Operators()
        self.lpt = LptReplay(inputs, parameters, self.settings, self.operators)
        self.lpt.ledger = self
        self.previous_round = 0
        self.tickets = {}
        self.deposits, self.earmarks, self.paid = {}, {}, {}
        self.fees, self.released = {}, {}
        self.payouts, self.pending = {}, {}
        self.listing = {}
        self.used = set()
        self.observed, self.refused = [], []
        self.network = 0
        self.fee_enabled = False
        self.fee_shares, self.fee_snapshots = {}, {}
        self.fee_pots = {}
        self.fee_drawn, self.pot_released = set(), set()
        self.withdrawn = {}
        self.releases = {}


    def balance(self, payer, node):
        return self.deposits[payer] if node is None else self.earmarks[payer].get(node, 0)

    def debit(self, payer, node, amount):
        if node is None:
            self.deposits[payer] -= amount
        elif amount:
            self.earmarks[payer][node] -= amount
        key = (payer, node)
        if key in self.pending:
            requested, ready = self.pending[key]
            remaining = min(requested, self.balance(payer, node))
            if remaining:
                self.pending[key] = (remaining, ready)
            else:
                del self.pending[key]


    def apply(self, s: dict):
        round_number = integer(s["round"])
        if round_number < self.previous_round:
            raise ValueError(f"ledger input error at step {s['step']}: round decreases")
        self.previous_round = round_number
        if s["action"] == "observe" and not s.get("node"):
            raise ValueError(f"ledger input error at step {s['step']}: observe requires a node")
        if s["action"] == "redeem":
            details = (s["payer"], s["node"], integer(s["face_micro_usdc"]),
                       integer(s["created_round"]))
            if s["ticket"] in self.tickets and self.tickets[s["ticket"]] != details:
                raise ValueError(f"ledger input error at step {s['step']}: ticket details changed")
            self.tickets[s["ticket"]] = details
        if s["action"] == "buy" and self.lpt.supply is None:
            raise ValueError("ledger input error: buy requires lpt_supply_wei")
        payer = s.get("payer")
        if payer is not None:
            self.deposits.setdefault(payer, 0)
            self.earmarks.setdefault(payer, {})
            self.released.setdefault(payer, 0)
        for key in ("node", "payout"):
            if key in s:
                self.paid.setdefault(s[key], 0)
        for key in ("node", "payout", "holder", "caller", "to"):
            if key in s:
                self.lpt.bal.setdefault(s[key], 0)
        if s["action"] == "fund" and "node" in s:
            self.earmarks[payer].setdefault(s["node"], 0)
        if s["action"] == "redeem":
            self.fees.setdefault(s["round"], {}).setdefault(s["node"], 0)
            self.fee_pots.setdefault(s["round"], {}).setdefault(s["node"], 0)
        if s["action"] in ("set_fee_share", "withdraw_fees", "release_fee_pots"):
            self.fee_enabled = True
        if s["action"] == "withdraw_fees":
            self.withdrawn.setdefault(s["holder"], 0)
        observed_before = len(self.observed)
        action = s["action"]
        round_number = integer(s["round"])
        node, payer = s.get("node"), s.get("payer")
        key = (payer, node)
        code = None
        for r in range(self.lpt.round + 1, round_number + 1):
            self.fee_snapshots[r] = self.fee_shares.copy()
        self.lpt.advance(round_number)
        if action == "register":
            self.payouts.setdefault(node, node)
        elif action == "set_service_uri":
            if not self.operators.may_act(s.get("caller", node), node):
                code = "NOT_AUTHORIZED"
            elif node not in self.payouts:
                code = "NOT_REGISTERED"
            elif s["uri"]:
                self.listing[node] = s["uri"]
            else:
                self.listing.pop(node, None)
        elif action == "observe_listing":
            observation = {"step": s["step"],
                           "listing": [{"node": n, "uri": uri}
                                       for n, uri in self.listing.items()],
                           "size": len(self.listing)}
            if "active_of" in s:
                observation["active"] = {n: n in self.payouts for n in s["active_of"]}
            self.observed.append(observation)
        elif action == "set_payout":
            # R-01, R-26: the operator key, then registration.
            if not self.operators.may_act(s.get("caller", node), node):
                code = "NOT_AUTHORIZED"
            elif node not in self.payouts:
                code = "NOT_REGISTERED"
            else:
                self.payouts[node] = s["payout"]
        elif action == "set_fee_share":
            if not self.operators.may_act(s.get("caller", node), node):
                code = "NOT_AUTHORIZED"
            elif node not in self.payouts:
                code = "NOT_REGISTERED"
            elif integer(s["kept_millionths"]) > MILLION:
                code = "CUT_OUT_OF_RANGE"
            else:
                self.fee_shares[node] = integer(s["kept_millionths"])
        elif action in ("withdraw_fees", "release_fee_pots"):
            rounds = [integer(r) for r in s["rounds"]]
            releasing = action == "release_fee_pots"
            if releasing:
                if node not in self.payouts:
                    raise ValueError(f"ledger input error at step {s['step']}: release requires a registered node")
                self.releases.setdefault(self.payouts[node], 0)
            stakes = {r: sum(b for (h, n), b in self.lpt.snapshots.get(r, {}).items() if n == node) for r in rounds}
            eligible = [r for r in rounds if not releasing or stakes[r] == 0]
            keys = [(r, node) if releasing else (s["holder"], r, node) for r in eligible]
            drawn = self.pot_released if releasing else self.fee_drawn
            if 0 in rounds:
                code = "NO_SUCH_ROUND"
            elif any(r >= round_number for r in rounds):
                code = "CLAIM_TOO_EARLY"
            elif len(set(keys)) != len(keys) or any(k in drawn for k in keys):
                code = "ALREADY_CLAIMED"
            else:
                for r, k in zip(eligible, keys):
                    pot = self.fee_pots.get(str(r), {}).get(node, 0)
                    if releasing:
                        self.releases[self.payouts[node]] += pot
                    else:
                        bond = self.lpt.snapshots[r].get((s["holder"], node), 0)
                        self.withdrawn[s["holder"]] += pot * bond // stakes[r] if bond else 0
                    drawn.add(k)
        elif action == "set_operator":
            code = self.operators.propose(s.get("caller", node), node, s["next"], node in self.payouts)
        elif action == "accept_operator":
            code = self.operators.accept(s["caller"], node)
        elif action == "announce":
            code, _ = self.settings.announce(s["caller"], integer(s["group"]), s["values"], round_number)
        elif action == "withdraw":
            code = self.settings.withdraw(s["caller"], integer(s["group"]), round_number)
        elif action == "fund":
            deposit = integer(s["deposit_micro_usdc"])
            earmark = integer(s["earmark_micro_usdc"])
            if earmark and node not in self.payouts:
                code = "NOT_REGISTERED"
            else:
                self.deposits[payer] += deposit
                if earmark:
                    self.earmarks[payer][node] += earmark
        elif action == "request_release":
            amount = integer(s["amount_micro_usdc"])
            if amount > self.balance(payer, node):
                code = "AMOUNT_TOO_LARGE"
            elif amount:
                self.pending[key] = (amount, round_number + self.parameters.release_wait_rounds)
            else:
                self.pending.pop(key, None)
        elif action == "release":
            amount, ready = self.pending.get(key, (0, 0))
            if not amount or round_number < ready:
                code = "RELEASE_NOT_READY"
            else:
                del self.pending[key]
                self.debit(payer, node, amount)
                self.released[payer] += amount
        elif action == "observe":
            self.observed.append({"step": s["step"],
                             "deposit_micro_usdc": max(0, self.deposits[payer] - self.pending.get((payer, None), (0, 0))[0]),
                             "claimable_micro_usdc": max(0, self.balance(payer, node) - self.pending.get(key, (0, 0))[0])})
        elif action == "redeem":
            created = integer(s["created_round"])
            if created > round_number:
                raise ValueError("R-22 gives no stable code for a future ticket")
            gross = min(integer(s["face_micro_usdc"]), self.deposits[payer] + self.balance(payer, node))
            reasons = []
            if node not in self.payouts:
                reasons.append("NOT_REGISTERED")
            if s["ticket"] in self.used:
                reasons.append("TICKET_USED")
            if round_number > created + self.parameters.ticket_validity_rounds:
                reasons.append("TICKET_EXPIRED")
            if not gross:
                reasons.append("NOTHING_TO_PAY")
            if len(reasons) > 1:
                raise ValueError("rulebook does not order simultaneous ledger refusals")
            if reasons:
                code = reasons[0]
            else:
                from_deposit = min(gross, self.deposits[payer])
                self.debit(payer, None, from_deposit)
                self.debit(payer, node, gross - from_deposit)
                # R-03: the fee cut in force in the round the redemption runs in.
                cut = gross * self.settings.values_at(1, round_number)[0] // MILLION
                kept, pot = fee_kept_and_pot(
                    cut, self.fee_snapshots[round_number].get(node, self.parameters.default_fee_share_millionths))
                self.fee_pots[s["round"]][node] += pot
                self.paid[self.payouts[node]] += kept
                self.parameters.rule_set.call("network-share-held", self, node, gross - cut)
                self.fees[s["round"]][node] += gross
                self.used.add(s["ticket"])
        else:
            if action == 'buy':
                spent = integer(s['usdc_micro_usdc'])
                if spent > self.network:
                    raise ValueError('ledger input error: buy exceeds network USDC')
                self.lpt.held_before_buy = self.network
                self.network -= spent
            code = self.lpt.act(s, self.payouts, self.fees, self.observed)
        if code:
            self.refused.append({"step": s["step"], "code": code})
        return ({"step": s["step"], "code": code} if code else
                deepcopy(self.observed[-1]) if len(self.observed) > observed_before else None)

    def apply_funded_faces(self, face: dict, tickets: list[str]):
        """Settle identical faces with distinct explicit IDs, flooring each face.

        Every ID is retained in the ordinary ticket registry and used set.
        The caller supplies IDs instead of face['ticket']; no synthetic ID can
        collide with a later ordinary redemption. Invalid groups raise before
        any state changes. This operation is not part of ledger input replay.
        """
        if face.get("action") != "redeem" or not tickets:
            raise ValueError("counted settlement requires redemption faces")
        if any(not isinstance(t, str) for t in tickets) or len(set(tickets)) != len(tickets):
            raise ValueError("counted settlement requires distinct ticket IDs")
        r = integer(face["round"])
        created = integer(face["created_round"])
        gross = integer(face["face_micro_usdc"])
        payer, node = face["payer"], face["node"]
        details = payer, node, gross, created
        if (r < self.previous_round or created > r or
                r > created + self.parameters.ticket_validity_rounds or
                node not in self.payouts or not gross):
            raise ValueError("counted settlement requires valid funded faces")
        if any(t in self.used or (t in self.tickets and self.tickets[t] != details)
               for t in tickets):
            raise ValueError("counted settlement ticket already used or changed")
        amount = gross * len(tickets)
        deposit = self.deposits.get(payer, 0)
        reserve = self.earmarks.get(payer, {}).get(node, 0)
        if amount > deposit + reserve:
            raise ValueError("counted settlement requires fully funded faces")
        if (payer, None) in self.pending or (payer, node) in self.pending:
            raise ValueError("counted settlement forbids pending releases")
        # The first face uses the ordinary path to establish round snapshots.
        self.apply({**face, "ticket": tickets[0]})
        remaining = len(tickets) - 1
        amount = gross * remaining
        from_deposit = min(amount, self.deposits[payer])
        self.debit(payer, None, from_deposit)
        self.debit(payer, node, amount - from_deposit)
        cut = gross * self.settings.values_at(1, r)[0] // MILLION
        kept, pot = fee_kept_and_pot(
            cut, self.fee_snapshots[r].get(node, self.parameters.default_fee_share_millionths))
        self.fee_pots[face["round"]][node] += pot * remaining
        self.paid[self.payouts[node]] += kept * remaining
        self.parameters.rule_set.call("network-share-held", self, node, (gross - cut) * remaining)
        self.fees[face["round"]][node] += amount
        for ticket in tickets[1:]:
            self.tickets[ticket] = details
            self.used.add(ticket)

    def bond(self, holder: str, node: str) -> dict:
        """R-15 execution bond remaining at node."""
        return {"staying_wei": self.lpt.staying.get((holder, node), 0)}

    def part(self, holder: str, node: str, earned_round: int | str):
        """R-24 stored node part; None means the node has not claimed."""
        if isinstance(earned_round, str):
            earned_round = integer(earned_round)
        key = ('node', earned_round, node)
        if key not in self.lpt.pots:
            return None
        return {"amount_wei": self.lpt.pots[key].get(holder, 0),
                "withdrawn": (*key, holder) in self.lpt.drawn}

    def staying_by_holder(self):
        holders = {}
        for (holder, node), amount in self.lpt.staying.items():
            if amount:
                holders.setdefault(holder, {})[node] = amount
        return holders

    def node_part_totals(self):
        totals = {}
        for (category, _, _), parts in self.lpt.pots.items():
            if category == "node":
                for holder, amount in parts.items():
                    totals[holder] = totals.get(holder, 0) + amount
        return totals

    def part_holders(self, node, earned):
        return tuple(h for h, part in self.lpt.pots.get(("node", earned, node), {}).items() if part)

    def round_fees(self, round_number):
        return self.fees.get(str(round_number), {}).copy()

    def minted_total(self):
        return sum(self.lpt.minted.values())

    def future_stake(self, round_number):
        if round_number <= self.lpt.round:
            raise ValueError("projected stake requires a future round")
        stakes = {}
        for (_, node), amount in self.lpt.staying.items():
            stakes[node] = stakes.get(node, 0) + amount
        for _, old, new, due, amount in self.lpt.transfers:
            node = new if due <= round_number else old
            stakes[node] = stakes.get(node, 0) + amount
        return stakes

    def result(self) -> dict:
        """Return a detached snapshot in the existing ledger output format."""
        fee_result = dict(fee_pots_micro_usdc=self.fee_pots, fees_withdrawn_micro_usdc=self.withdrawn,
                          pots_released_micro_usdc=self.releases) if self.fee_enabled else {}
        return deepcopy({**({"owed_micro_usdc": {n: getattr(self, "owed", {}).get(n, 0) for n in self.payouts}} if self.parameters.rule_set.candidate else {}), **fee_result, **self.lpt.result(), "deposits_micro_usdc": self.deposits, "earmarks_micro_usdc": self.earmarks,
                "paid_micro_usdc": self.paid, "released_micro_usdc": self.released,
                "network_micro_usdc": self.network, "fees_micro_usdc": self.fees,
                "total_fees_micro_usdc": {r: sum(nodes.values()) for r, nodes in self.fees.items()},
                "observed": self.observed, "refused": self.refused})


def ledger(inputs: dict, parameters: Parameters) -> dict:
    replay = Ledger(inputs, parameters)
    for step in inputs["steps"]:
        replay.apply(step)
    return replay.result()


def median_score(members: list, votes: dict) -> int:
    """R-11: missing votes are full; even medians floor."""
    values = sorted(integer(votes[m]) if m in votes else MILLION for m in members)
    if len(set(members)) != len(members) or any(v > MILLION for v in values):
        raise ValueError("invalid members or score")
    if not values:
        return MILLION
    n = len(values)
    return (values[(n - 1) // 2] + values[n // 2]) // 2


def split(paid: int, inputs: dict) -> dict:
    """R-24: cut first, holder floors second; dust stays in Claims."""
    cut_rate = integer(inputs["cut_millionths"])
    if cut_rate > MILLION:
        raise ValueError("cut out of range")
    bonds = {h: integer(b) for h, b in inputs["bonds_wei"].items()}
    total = sum(bonds.values())
    cut = paid * cut_rate // MILLION
    pot = paid - cut
    parts = {h: pot * b // total if total else 0 for h, b in bonds.items()}
    return {"cut_wei": cut, "pot_wei": pot, "parts_wei": parts,
            "dust_wei": pot - sum(parts.values())}


def validators(inputs: dict, parameters: Parameters) -> dict:
    """R-13: calls edit next round seats, never current membership."""
    current, pending, opted = [], [], set()
    votes, observed, refused = {}, [], []
    settings = Settings(parameters, inputs.get("authority"), inputs.get("addresses"))
    operators = Operators()
    previous = 0
    stakes, history, position = {}, None, 0
    for step in inputs["steps"]:
        r = integer(step["round"])
        if r < previous:
            raise ValueError("validator rounds decrease")
        if r > previous:
            for node in set(current) - set(pending):
                votes.pop(node, None)
            current = pending.copy()
            previous = r
        # Stable ordering preserves the last update within a round. Build on
        # the first step so an empty replay still ignores its stake history.
        if history is None:
            history = sorted(((integer(e["from_round"]), e) for e in inputs["stakes"]),
                             key=lambda item: item[0])
        while position < len(history) and history[position][0] <= r:
            entry = history[position][1]
            stakes.update({n: integer(v) for n, v in entry["stake_wei"].items()})
            position += 1
        node, action = step.get("node"), step["action"]
        code = None
        # R-26: rotation and R-25: parameter changes ride in the same steps.
        if action in ("set_operator", "accept_operator", "announce", "withdraw"):
            if action == "set_operator":
                code = operators.propose(step.get("caller", node), node, step["next"],
                                         node not in inputs.get("unregistered", []))
            elif action == "accept_operator":
                code = operators.accept(step["caller"], node)
            elif action == "announce":
                code, _ = settings.announce(step["caller"], integer(step["group"]), step["values"], r)
            else:
                code = settings.withdraw(step["caller"], integer(step["group"]), r)
            if code:
                refused.append({"step": step["step"], "code": code})
            continue
        # Units: identity precedes node status and amount.
        if (action in ("opt_in", "opt_out", "vote")
                and not operators.may_act(step.get("caller", node), node)):
            refused.append({"step": step["step"], "code": "NOT_AUTHORIZED"})
            continue
        if action == "opt_in" and node in inputs.get("unregistered", []):
            refused.append({"step": step["step"], "code": "NOT_REGISTERED"})
            continue
        if action in ("seat", "opt_in"):
            repeated = node in opted
            if action == "opt_in":
                opted.add(node)
            if action == "opt_in" and repeated:
                continue
            if node not in opted:
                code = "NOT_OPTED_IN"
            elif node not in pending:
                # R-13, R-25: the set size in force in the round the call
                # runs in, never one that can still be withdrawn.
                size = settings.values_at(5, r)[0]
                smallest = min(reversed(pending), key=lambda n: stakes.get(n, 0)) if pending else None
                if not stakes.get(node, 0) or (len(pending) >= size
                        and stakes[node] <= stakes.get(smallest, 0)):
                    code = "STAKE_TOO_LOW"
                else:
                    if len(pending) >= size:
                        pending.remove(smallest)
                    pending.append(node)
                    # R-13: undoing an exit preserves current tenure.
                    # Newcomers stay after current members, in call order.
                    pending.sort(key=lambda n: current.index(n)
                                 if n in current else len(current))
            if action == "opt_in":
                code = None
        elif action in ("opt_out", "unseat"):
            if action == "opt_out":
                opted.discard(node)
            if node in pending and (action == "opt_out" or stakes.get(node, 0) == 0):
                pending.remove(node)
        elif action == "vote":
            value = integer(step["score"])
            if node not in current:
                code = "NOT_VALIDATOR"
            elif value > MILLION:
                code = "SCORE_OUT_OF_RANGE"
            else:
                votes.setdefault(node, {})[step["target"]] = step["score"]
        elif action == "observe":
            target = step["target"]
            standing = {n: v[target] for n, v in votes.items() if target in v}
            observed.append({"step": step["step"], "members": sorted(current),
                             "score": median_score(current, standing)})
        else:
            raise ValueError(f"unknown validator action: {action}")
        if code:
            refused.append({"step": step["step"], "code": code})
    return {"observed": observed, "refused": refused}


class LptReplay:
    """Round snapshots are immutable; execution balances change immediately."""

    def __init__(self, inputs, parameters, settings, operators):
        from collections import defaultdict
        self.p = parameters
        self.settings, self.operators = settings, operators
        self.members = inputs.get('members', {})
        self.bal = {s[k]: 0 for s in inputs['steps'] for k in
                    ('node', 'payout', 'holder', 'caller', 'to') if k in s}
        self.bal.update(dict.fromkeys(('Claims', 'StakeLedger', 'Treasury'), 0))
        self.staying = defaultdict(int)
        self.transfers, self.unbonded = [], []
        self.cuts, self.snapshots, self.cut_snapshots = {}, {}, {}
        self.shares, self.minted, self.pots = {}, {}, {}
        self.node_bonds, self.node_stakes, self.total_stakes = {}, {}, {}
        self.claim_contexts = {}
        self.drawn = set()
        self.round = 0
        self.enabled = False
        self.bought = {}
        self.closed_burns = set()
        if "lpt_supply_wei" not in inputs and any(s["action"] == "buy" for s in inputs["steps"]):
            raise ValueError("ledger input error: buy requires lpt_supply_wei")
        self.supply = integer(inputs["lpt_supply_wei"]) if "lpt_supply_wei" in inputs else None
        self.burned = 0

    def advance(self, r):
        while self.round < r:
            self.round += 1
            for t in self.transfers[:]:
                h, old, new, due, amount = t
                if due <= self.round:
                    self.staying[h, new] += amount
                    self.transfers.remove(t)
            bonds = dict(self.staying)
            for h, old, new, due, amount in self.transfers:
                bonds[h, old] = bonds.get((h, old), 0) + amount
            self.snapshots[self.round] = bonds
            indexed = {}
            for (holder, node), amount in bonds.items():
                indexed.setdefault(node, {})[holder] = amount
            stakes = {node: sum(holders.values()) for node, holders in indexed.items()}
            self.node_bonds[self.round] = indexed
            self.node_stakes[self.round] = stakes
            self.total_stakes[self.round] = sum(stakes.values())
            self.cut_snapshots[self.round] = self.cuts.copy()

    def unbonding(self, r):
        """R-15: the unbonding period in force in the round of the unbond or transfer."""
        return self.settings.values_at(7, r)[0]

    def details(self, r, node):
        return {'cut_millionths': str(self.cut_snapshots[r].get(node, self.p.default_reward_cut_millionths)),
                'bonds_wei': {h: str(b) for h, b in self.node_bonds[r].get(node, {}).items()}}

    def pay(self, r, node, amount, category, payouts, bought=0):
        details = self.details(r, node)
        cut = integer(details['cut_millionths'])
        emission_cut = amount * cut // MILLION
        bought_cut = bought * cut // MILLION
        pot = amount - emission_cut + bought - bought_cut
        bonds = {h: integer(b) for h, b in details['bonds_wei'].items()}
        stake = sum(bonds.values())
        self.pots[category, r, node] = {h: pot * b // stake if b else 0 for h, b in bonds.items()}
        self.bal[payouts[node]] += emission_cut + bought_cut
        self.bal['Claims'] += amount - emission_cut - bought_cut

    def act(self, s, payouts, fees, observed):
        self.enabled = True
        a, r, n, h = s['action'], self.round, s.get('node'), s.get('holder')
        amount = integer(s.get('amount_wei', '0'))
        if a == 'grant_lpt':
            self.bal[s['to']] += amount
        elif a == 'buy':
            b, t, v = self.settings.values_at(8, r)
            taken = integer(s['lpt_wei']) * b // MILLION
            pool = integer(s['lpt_wei']) - taken
            treasury, validators = pool * t // MILLION, pool * v // MILLION
            record = self.bought.setdefault(str(r), dict(nodes_wei=0, validators_wei=0, paid_wei=0, burned=False))
            burned = self.p.rule_set.call("burn-share-placed", taken,
                self.ledger, integer(s['usdc_micro_usdc']), self.held_before_buy, record)
            record['nodes_wei'] += pool - treasury - validators
            record['validators_wei'] += validators
            self.bal['Treasury'] += treasury
            self.bal['Claims'] += pool - treasury
            self.burned += burned
        elif a == 'burn_unpaid':
            earned = integer(s['earned_round'])
            if not earned:
                return 'NO_SUCH_ROUND'
            if r < earned + self.settings.for_round(earned).reward_delay_rounds + 22:
                return 'CLAIM_TOO_EARLY'
            record = self.bought.get(str(earned))
            if earned in self.closed_burns:
                return 'ALREADY_CLAIMED'
            unpaid = record['nodes_wei'] - record['paid_wei'] if record else 0
            self.bal['Claims'] -= unpaid
            self.burned += unpaid
            self.closed_burns.add(earned)
            if record is not None:
                record['burned'] = True
        elif a == 'set_cut':
            # R-24 and Units: who, then registration, then cut.
            if not self.operators.may_act(s.get('caller', n), n):
                return 'NOT_AUTHORIZED'
            if n not in payouts:
                return 'NOT_REGISTERED'
            cut = integer(s['cut_millionths'])
            if cut > MILLION:
                return 'CUT_OUT_OF_RANGE'
            self.cuts[n] = cut
        elif a == 'observe_stake':
            observed.append({'step': s['step'], 'stake_wei': self.node_stakes[r].get(n, 0), 'total_stake_wei': self.total_stakes[r]})
        elif a in ('bond', 'transfer', 'unbond', 'unbond_transfer', 'rebond'):
            old, new = s.get('from', n), s.get('to', n)
            if a in ('bond', 'transfer', 'rebond') and new not in payouts:
                return 'NOT_REGISTERED'
            # R-15: same-node refusal precedes amount checks.
            if a in ('transfer', 'unbond_transfer') and old == new:
                return 'SAME_NODE'
            if a == 'bond':
                if amount > self.bal[h]:
                    raise ValueError('bond exceeds holder LPT')
                self.bal[h] -= amount
                self.bal['StakeLedger'] += amount
                self.staying[h, n] += amount
            elif a in ('transfer', 'unbond'):
                if amount > self.staying[h, old]:
                    return 'AMOUNT_TOO_LARGE'
                self.staying[h, old] -= amount
                if a == 'transfer':
                    self.transfers.append([h, old, new, r + self.unbonding(r), amount])
                else:
                    self.unbonded.append([h, old, r + self.unbonding(r), amount])
            else:
                records = (sorted([t for t in self.transfers if t[:3] == [h, old, new]], key=lambda t: t[-2], reverse=True)
                           if a == 'unbond_transfer' else list(reversed([t for t in self.unbonded if t[:2] == [h, n] and t[-2] > r])))
                if amount > sum(t[-1] for t in records):
                    return 'AMOUNT_TOO_LARGE'
                remaining = amount
                for t in records:
                    take = min(remaining, t[-1]); t[-1] -= take; remaining -= take
                if a == 'rebond':
                    self.staying[h, n] += amount
                else:
                    self.unbonded.append([h, old, r + self.unbonding(r), amount])
        elif a == 'withdraw_unbonded':
            records = [t for t in self.unbonded if t[0] == h and t[-2] <= r]
            value = sum(t[-1] for t in records)
            if not value:
                return 'UNBOND_NOT_READY'
            for t in records:
                self.unbonded.remove(t)
            self.bal[h] += value
            self.bal['StakeLedger'] -= value
        elif a in ('claim', 'mint_shares'):
            earned = integer(s['earned_round'])
            if a == 'claim' and not self.operators.may_act(s['caller'], n):
                return 'NOT_AUTHORIZED'
            # R-18 and R-12: round zero follows authorization.
            if earned == 0:
                return 'NO_SUCH_ROUND'
            if a == 'claim' and n not in payouts:
                return 'NOT_REGISTERED'
            if a == 'mint_shares':
                if earned >= r:
                    return 'CLAIM_TOO_EARLY'
                if str(earned) in self.shares:
                    return 'ALREADY_CLAIMED'
                members = self.members.get(str(earned), [])
                # R-07, R-10, R-05: the earning round's shares and ceiling.
                values, cap = self.settings.for_round(earned), self.settings.ceiling_at(earned)
                stakes = {m: self.node_stakes[earned].get(m, 0) for m in members}
                result = validator_pay({'members': [{'node': m, 'stake_wei': str(stakes[m])} for m in members]}, values, cap)
                shares = fixed_shares(values, cap)
                self.shares[str(earned)] = shares
                value = sum(shares.values())
                self.bal['Treasury'] += shares['treasury_wei'] + result['to_treasury_wei']
                bought = self.bought.get(str(earned), {}).get('validators_wei', 0)
                total = sum(stakes.values())
                portions = {m: bought * stake // total if total else 0 for m, stake in stakes.items()}
                remainder = bought - sum(portions.values())
                self.bal['Treasury'] += remainder
                self.bal['Claims'] -= remainder
                for m, paid in result['paid_wei'].items():
                    self.pay(earned, m, paid, 'validator', payouts, portions[m])
            else:
                earned_input = {'round': str(earned - 1)}
                context = None
                if earned < r:
                    # Registration only adds nodes; payout changes do not change inputs.
                    key = earned, len(payouts)
                    context = self.claim_contexts.get(key)
                    if context is None:
                        fees_in_round = fees.get(str(earned), {})
                        stakes = self.node_stakes[earned]
                        nodes = {m: Node(m, fees_in_round.get(m, 0), stakes.get(m, 0), MILLION)
                                 for m in payouts}
                        context = nodes, sum(m.fees for m in nodes.values()), sum(m.stake for m in nodes.values())
                        self.claim_contexts[key] = context
                # R-12, R-20: the score source in force when the claim runs; a
                # source a step's scores do not name answers 10^6.
                source = self.settings.values_at(6, r)[0]
                score = s['score'] if 'score' in s else s['scores'].get(source, str(MILLION))
                result = claim({'claim_round': str(r - 1), 'node': n, 'score': score, 'already_paid': ('node', earned, n) in self.pots},
                               earned_input, self.settings.for_round(earned), lambda: self.settings.ceiling_at(earned), context)
                if 'code' in result:
                    return result['code']
                value = result['paid_wei']
                nodes, total_fees, total_stake = context
                bought = reward(replace(self.p, node_emission_share_millionths=MILLION),
                                self.bought.get(str(earned), {}).get('nodes_wei', 0),
                                nodes[n], total_fees, total_stake, integer(score))
                if str(earned) in self.bought:
                    self.bought[str(earned)]['paid_wei'] += bought
                self.pay(earned, n, value, 'node', payouts, bought)
            if value > 0:
                self.minted[str(earned)] = self.minted.get(str(earned), 0) + value
        elif a in ('withdraw_parts', 'withdraw_validator_parts'):
            category = 'node' if a == 'withdraw_parts' else 'validator'
            rounds = [integer(v) for v in s['rounds']]
            # R-24: zero anywhere refuses the entire list before other checks.
            if 0 in rounds:
                return 'NO_SUCH_ROUND'
            keys = [(category, e, n, h) for e in rounds]
            already = len(set(keys)) != len(keys) or any(k in self.drawn for k in keys)
            missing = any((category, e, n) not in self.pots and (category == 'node' or str(e) not in self.shares) for e in rounds)
            if already and missing:
                raise ValueError('ledger input error: R-24 does not order simultaneous ALREADY_CLAIMED and NOT_CLAIMED refusals')
            if already:
                return 'ALREADY_CLAIMED'
            if missing:
                return 'NOT_CLAIMED'
            value = sum(self.pots.get((category, e, n), {}).get(h, 0) for e in rounds)
            self.drawn.update(keys)
            self.bal[h] += value
            self.bal['Claims'] -= value
        else:
            raise ValueError(f'unknown ledger action: {a!r}')

    def result(self):
        return ({**({'bought_wei': self.bought, 'lpt_supply_wei': self.supply + sum(self.minted.values()) - self.burned} if self.supply is not None else {}), 'lpt_wei': self.bal, 'shares_wei': self.shares,
                 'minted_for_round_wei': self.minted, 'lpt_minted_wei': sum(self.minted.values())} if self.enabled else {})


# R-16: the buyback. Amounts are integers: USDC in µUSDC, LPT in wei, a
# price µUSDC per wei as UQ112x112. Python integers never wrap, so every
# product is taken at full width. The pool keeps its cumulative price as
# Uniswap v2 keeps it (rule 3): the sum modulo 2^256, and its time as a
# uint32, so the seconds since its last update are counted modulo 2^32. The
# Buyback's own elapsed (now - O.time) is not: rule 3 gives it in full.
WORD = 1 << 256
UINT32 = 1 << 32
UINT112 = (1 << 112) - 1
BUYBACK_ACTIONS = {
    "job": {"face_micro_usdc"},
    "seed": {"usdc_micro_usdc", "lpt_wei"},
    "swap": {"usdc_micro_usdc", "lpt_wei"},
    "announce": {"caller", "group", "values"},
    "poke": set(),
    "buy": set(),
}


class TestPool:
    """The pool's reserves and v2's cumulative price of LPT in µUSDC per wei."""

    def __init__(self):
        self.usdc = self.lpt = 0
        self.cumulative = self.last = 0

    def price(self) -> int:
        return (self.usdc << 112) // self.lpt

    def cumulative_at(self, now: int) -> int:
        """What a reader sees: the stored sum plus the time since the update.

        v2's pair and its reader keep block times as uint32 and subtract them
        modulo 2^32, so a gap of 2^32 s or more counts only its remainder.
        """
        held_for = (now - self.last) % UINT32
        if held_for and self.usdc and self.lpt:
            return (self.cumulative + self.price() * held_for) % WORD
        return self.cumulative

    def move(self, now: int, usdc_in: int, lpt_in: int, lpt_out: int) -> None:
        """Update the cumulative from the old reserves, then change them."""
        self.cumulative, self.last = self.cumulative_at(now), now
        self.usdc += usdc_in
        self.lpt += lpt_in - lpt_out
        if self.usdc > UINT112 or self.lpt > UINT112:
            raise ValueError("a reserve passes v2's 112 bits")


def amount_out(usdc_in: int, usdc: int, lpt: int) -> int:
    """v2's getAmountOut with the 0.3% fee."""
    return usdc_in * 997 * lpt // (1000 * usdc + 997 * usdc_in)


def buyback(inputs: dict, parameters: Parameters) -> dict:
    """R-16 and R-03: replay jobs, the pool and the Buyback from inputs alone."""
    burn = parameters.buyback_burn_ppm
    interval = parameters.buyback_twap_seconds
    slippage = parameters.buyback_max_slippage_ppm
    every = parameters.buyback_every_rounds
    supply = integer(inputs["lpt_supply_wei"])
    pool = TestPool()
    held = 0
    last_buy = None              # lastBuyRound, none before the first buy
    observations = None          # (O0, O1), each (cumulative, time)
    bought, refused = [], []
    pool_states = []
    observe_pool = boolean(inputs.get("observe_pool", False))
    settings = (Settings(parameters, inputs.get("authority"))
                if any(s.get("action") == "announce" for s in inputs["steps"]) else None)
    previous_round, previous_time, labels = 1, 0, set()

    for s in inputs["steps"]:
        label, action = s["step"], s.get("action")
        where = f"buyback input error at step {label}"
        if label in labels:
            raise ValueError(f"{where}: step repeated")
        labels.add(label)
        if action not in BUYBACK_ACTIONS:
            raise ValueError(f"{where}: unknown action {action!r}")
        extra = set(s) - {"step", "round", "time", "action"} - BUYBACK_ACTIONS[action]
        if extra:
            raise ValueError(f"{where}: {action} takes no {', '.join(sorted(extra))}")
        now_round, now = integer(s["round"]), integer(s["time"])
        if now_round < 1:
            raise ValueError(f"{where}: rounds are numbered from 1")
        if now_round < previous_round or now < previous_time:
            raise ValueError(f"{where}: round or time decreases")
        previous_round, previous_time = now_round, now
        code, args = None, None

        if action == "job":
            # R-03: the node's cut floors; the network share is the rest.
            face = integer(s["face_micro_usdc"])
            cut = (settings.values_at(1, now_round)[0] if settings
                   else parameters.node_cut_millionths)
            held += face - face * cut // MILLION

        elif action == "seed":
            pool.move(now, integer(s["usdc_micro_usdc"]), integer(s["lpt_wei"]), 0)

        elif action == "swap":
            if ("usdc_micro_usdc" in s) == ("lpt_wei" in s):
                raise ValueError(f"{where}: swap needs exactly one input token")
            if not (pool.usdc and pool.lpt):
                raise ValueError(f"{where}: a swap needs both reserves")
            selling = "lpt_wei" in s
            quantity = integer(s["lpt_wei"] if selling else s["usdc_micro_usdc"])
            received = (amount_out(quantity, pool.lpt, pool.usdc) if selling
                        else amount_out(quantity, pool.usdc, pool.lpt))
            if received == 0:
                token = "USDC" if selling else "LPT"
                raise ValueError(f"{where}: a swap must receive some {token}")
            if selling:
                pool.move(now, -received, quantity, 0)
            else:
                pool.move(now, quantity, 0, received)

        elif action == "announce":
            if integer(s["group"]) != 1:
                raise ValueError(f"{where}: only group 1 announcements are supported")
            if "authority" not in inputs:
                raise ValueError(f"{where}: announcements need an authority")
            code, _ = settings.announce(s["caller"], 1, s["values"], now_round)

        elif action == "poke":
            # Rule 8, refused in rule 11's order (one pool, so never POOL_INVALID).
            if not (pool.usdc and pool.lpt):
                code = "NO_LIQUIDITY"
            elif observations is None:
                here = (pool.cumulative_at(now), now)
                observations = (here, here)
            elif now - observations[1][1] >= interval:
                observations = (observations[1], (pool.cumulative_at(now), now))
            else:
                code, args = "NOT_DUE", [observations[1][1] + interval]

        else:  # buy, rules 2 to 7, refused in rule 11's order
            if last_buy is not None and now_round < last_buy + every:
                code, args = "ALREADY_BOUGHT", [last_buy + every]
            elif held == 0:
                code = "NOTHING_HELD"
            elif not (pool.usdc and pool.lpt):
                code = "NO_LIQUIDITY"
            elif observations is None:
                code, args = "TWAP_NOT_READY", [0, interval]
            else:
                # Rule 3: O1 when an observation is due, else O0.
                cumulative = pool.cumulative_at(now)
                due = now - observations[1][1] >= interval
                observed = observations[1] if due else observations[0]
                elapsed = now - observed[1]
                if elapsed < interval:
                    code, args = "TWAP_NOT_READY", [elapsed, interval]
                else:
                    twap = (cumulative - observed[0]) % WORD // elapsed
                    # Rule 4: the most the bound allows.
                    ru, rl = pool.usdc, pool.lpt
                    limit = twap * (MILLION + slippage) // MILLION * 997 * rl
                    base = (1000 * ru) << 112
                    max_in = (limit - base) // (997 << 112) if limit > base else 0
                    # Rule 5: one quote, then the least input for it, rounded up.
                    cap = min(held, max_in)
                    lpt_out = amount_out(cap, ru, rl) if cap else 0
                    if lpt_out == 0:
                        code, args = "SLIPPAGE", [held, max_in]
                    else:
                        usdc_in = -(-1000 * ru * lpt_out // (997 * (rl - lpt_out)))
                        # Rule 7: record, draw, swap and burn, in one transaction.
                        if due:
                            observations = (observations[1], (cumulative, now))
                        last_buy = now_round
                        held -= usdc_in
                        pool.move(now, usdc_in, 0, lpt_out)
                        burned = parameters.rule_set.call("burn-share-placed", lpt_out * burn // MILLION)
                        supply -= burned
                        bought.append({"step": label, "usdc_in_micro_usdc": usdc_in,
                                       "lpt_out_wei": lpt_out, "burned_wei": burned,
                                       "max_in_micro_usdc": max_in, "twap_x112": twap})

        pool_states.append({"step": label, "usdc_micro_usdc": pool.usdc, "lpt_wei": pool.lpt})
        if code:
            refused.append({"step": label, "code": code, **({"args": args} if args else {})})

    return {"bought": bought, "refused": refused,
            **({"pool_states": pool_states} if observe_pool else {}),
            "held_micro_usdc": held,
            "reserve_usdc_micro_usdc": pool.usdc, "reserve_lpt_wei": pool.lpt,
            "lpt_supply_wei": supply}


def upgrades(inputs: dict) -> dict:
    """Replay R-27. Other-contract calls model only their own stop gate."""
    upgrader, pauser = inputs["upgrader"], inputs["pauser"]
    if "zero" in (upgrader, pauser) or len({upgrader, pauser, inputs["authority"]}) != 3:
        raise ValueError("invalid deployment keys")
    sides_by_contract = {
        "Broker": ("USDC",),
        "StakeLedger": ("LPT",), "Claims": ("LPT",),
        "Scores": ("LPT",), "Buyback": ("LPT",),
        "Parameters": ("USDC", "LPT"), "Registry": ("USDC", "LPT"),
        "RoundClock": ("USDC", "LPT"),
    }
    gated = {
        "Broker": {"fund", "requestRelease", "release", "redeemWinningTicket", "drawNetwork", "withdrawFees", "releaseFeePots"},
        "StakeLedger": {"bond", "unbond", "transferBond", "unbondTransfer", "rebond", "withdrawUnbonded"},
        "Claims": {"claim", "withdrawParts", "mintRoundShares", "withdrawValidatorParts", "creditBought", "burnUnpaid"},
        "Buyback": {"buy"},
    }
    result = {key: [] for key in ("announced", "applied", "stops", "lifted", "named", "observed", "refused")}
    pending, stops = {}, {"USDC": 0, "LPT": 0}
    named, counts_from = "zero", 0
    previous_round, previous_step = 0, 0
    for step in sorted(inputs["steps"], key=lambda s: integer(s["step"])):
        label, now = step["step"], integer(step["round"])
        number = integer(label)
        if number <= previous_step or now < max(1, previous_round):
            raise ValueError("duplicate step, round zero or decreasing round")
        previous_step, previous_round = number, now
        if named != "zero" and now >= counts_from:
            pauser, named, counts_from = named, "zero", 0
        action = step["action"]
        contract = step.get("contract")
        code, args, by_call = None, [], False
        active = {side: now < end for side, end in stops.items()}
        if action in ("set_stop", "lift_stop"):
            if step["side"] not in ("USDC", "LPT", "BOTH"):
                raise ValueError("unknown stop side")
            sides = ["USDC", "LPT"] if step["side"] == "BOTH" else [step["side"]]
        privileged = {"announce_upgrade", "apply_upgrade", "withdraw_upgrade", "lift_stop", "name_pauser", "remove_pauser"}
        if action in privileged and step["caller"] != upgrader:
            code = "NOT_AUTHORIZED"
        elif action == "set_stop" and (pauser == "zero" or step["caller"] != pauser):
            code = "NOT_AUTHORIZED"
        elif action in ("announce_upgrade", "apply_upgrade", "withdraw_upgrade", "observe_pending") and contract not in sides_by_contract:
            code, args = "NOT_UPGRADEABLE", [contract]
        elif action == "announce_upgrade":
            address = step["code"]
            if not boolean(inputs["addresses"].get(address, {}).get("code", False)):
                code, args = "CODE_INVALID", [address]
            else:
                pending[contract] = {"code": address, "call": step.get("call", ""),
                                     "applies_from": now + 7, "lapses_at": now + 28}
                result["announced"].append({"step": label, "applies_from": now + 7, "lapses_at": now + 28})
        elif action in ("apply_upgrade", "withdraw_upgrade"):
            announcement = pending.get(contract)
            under_stop = all(active[side] for side in sides_by_contract[contract])
            if announcement is None:
                code = "NOTHING_PENDING"
            elif action == "withdraw_upgrade":
                del pending[contract]
            elif now >= announcement["lapses_at"]:
                code, args = "UPGRADE_LAPSED", [announcement["lapses_at"]]
            elif now < announcement["applies_from"] and not under_stop:
                code, args = "UPGRADE_NOT_READY", [announcement["applies_from"]]
            elif not boolean(inputs["addresses"][announcement["code"]]["code"]):
                code, args = "CODE_INVALID", [announcement["code"]]
            elif announcement["call"] and announcement["call"] in inputs["addresses"][announcement["code"]].get("refuses", []):
                by_call = True
            else:
                del pending[contract]
                result["applied"].append({"step": label, "under_stop": under_stop})
        elif action == "set_stop":
            for side in sides:
                stops[side] = now + 7
            result["stops"].append({"step": label, "ends_at": now + 7})
        elif action == "lift_stop":
            lifted = [side for side in sides if active[side]]
            if not lifted:
                code = "NOT_STOPPED"
            else:
                for side in lifted:
                    stops[side] = 0
                result["lifted"].append({"step": label, "sides": lifted})
        elif action == "name_pauser":
            if step["next"] in ("zero", upgrader):
                code = "KEY_INVALID"
            else:
                named, counts_from = step["next"], now + 7
                result["named"].append({"step": label, "counts_from": counts_from})
        elif action == "remove_pauser":
            pauser, named, counts_from = "zero", "zero", 0
        elif action == "observe_keys":
            result["observed"].append({"step": label, "pauser": pauser, "named": named, "counts_from": counts_from})
        elif action == "observe_pending":
            result["observed"].append({"step": label, **pending.get(contract, {
                "code": "zero", "call": "", "applies_from": 0, "lapses_at": 0})})
        elif action == "call":
            if step["function"] in gated.get(contract, set()) and active[sides_by_contract[contract][0]]:
                code = "STOPPED"
        else:
            raise ValueError(f"unknown upgrades action: {action}")
        if code:
            result["refused"].append({"step": label, "code": code, **({"args": args} if args else {})})
        elif by_call:
            result["refused"].append({"step": label, "by_call": True})
    return result
