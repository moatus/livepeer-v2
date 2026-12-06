"""The record's figures a rule defines, each the calculator's: for one chain
round's fees and stake, each node's kept fees (R-03) and eligible reward
(R-08), and what the stake cap and rounding leave of the nodes' part
(capped_wei, R-05, R-09, R-19).

It calls the calculator in calculator/ under the rulebook below and reads
nothing else: every way of running computes these figures here, and it is
the only file of the simulator that imports the calculator.

Each function that gives parameters, a ledger or a figure takes the rule
set its figures are read under, `rules`, as a keyword with no default, and
its caches are keyed by it, so no route to the calculator is left on a rule
set nobody chose. A scenario's rule set is `Scenario.candidate`: None, the
rulebook's, is the only one the calculator holds today.
"""
from __future__ import annotations

import json
import sys
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULEBOOK = "october-main-text-v9"  # the rulebook the record's figures are read under (v9 holds every case of v8)
SCORE = 10**6  # the full score: a node's eligible reward is its pay at it (R-11)


class CalculatorMissing(Exception):
    pass


def parameters_of(values: dict, *, rules: str | None):
    """The calculator's parameters for these values, under the rulebook's
    profile, whose R-28 pays out what a buy does not burn (a buy's cuts
    other than the whole burned are taken, as the profile's examples are),
    and the rule set `rules`."""
    if rules is not None:
        raise ValueError(f"no rule set {rules!r}: the calculator holds the rulebook's only")
    from dataclasses import replace
    from reference import Parameters
    return replace(Parameters.from_strings(values), bought_rewards=True)


@cache
def calculator(*, rules: str | None):
    """The calculator's `calculate`, its parameters under the rule set
    `rules`, and the rulebook's parameter values."""
    try:
        sys.path.insert(0, str(ROOT / "calculator"))
        from reference import calculate
        values = json.loads((ROOT / "vectors" / f"{RULEBOOK}.json").read_text())["parameters"]
    except (ImportError, OSError) as error:
        raise CalculatorMissing(f"the calculator or its examples are missing: {error}") from None
    return calculate, parameters_of(values, rules=rules), values


@cache
def changed_calculator(changed: tuple[tuple[str, int], ...], *, rules: str | None):
    """The calculator under the rule set's parameters with these changed."""
    calculate, parameters, values = calculator(rules=rules)
    if not changed:
        return calculate, parameters, values
    values = {**values, **{k: str(v) for k, v in changed}}
    return calculate, parameters_of(values, rules=rules), values


def ledger(inputs: dict, changed: dict[str, int] | None = None, *, rules: str | None):
    """A new ledger of the calculator's from these inputs, under the rule set's
    parameters with `changed`: every ledger a run or its replay keeps is
    made here."""
    _, parameters, _ = changed_calculator(tuple(sorted((changed or {}).items())), rules=rules)
    from reference import Ledger
    return Ledger(inputs, parameters)


def round_figures(chain_round: int, fees: dict[str, int], stake_wei: dict[str, int],
                  changed: dict[str, int] | None = None, tickets: dict[str, dict[int, int]] | None = None,
                  *, rules: str | None) -> dict:
    """The calculator's figures for a chain round with these fees and stakes,
    under the rulebook's parameters with `changed` (a scenario's [deployment],
    in force in every round the record holds), by node:
    {"capped_wei": str, "nodes": {node: {"kept": int, "eligible_wei": str}}}.
    A node's kept is split ticket by ticket, as R-03 floors each ticket's
    node amount: `tickets` gives each node's settled tickets as {gross: count}."""
    calculate, parameters, values = changed_calculator(tuple(sorted((changed or {}).items())), rules=rules)
    nodes = [{"node": n, "fees_micro_usdc": str(fees.get(n, 0)), "stake_wei": str(stake_wei[n]), "score": str(SCORE)}
             for n in stake_wei]
    # R-05: a chain round's ceiling is at emission index one less than the round.
    rewards = calculate("round", {"round": str(chain_round - 1), "nodes": nodes}, parameters, {})
    ceiling = calculate("ceiling", {"round": str(chain_round - 1)}, parameters, {})["ceiling_wei"]
    out = {}
    for n in nodes:
        kept = 0
        for gross, count in (tickets or {}).get(n["node"], {}).items():
            split = calculate("fee-split", {"gross_micro_usdc": str(gross),
                                            "kept_millionths": values["default_fee_share_millionths"],
                                            "bonds_wei": {n["node"]: n["stake_wei"]}}, parameters, {})
            kept += count * int(split["node_micro_usdc"])
        out[n["node"]] = {"kept": kept, "eligible_wei": str(rewards["paid_wei"][n["node"]])}
    return {"capped_wei": str(ceiling - rewards["minted_wei"]), "nodes": out}


def buyback(steps: list[dict], changed: dict[str, int] | None = None, authority: str | None = None,
            observe_pool: bool = False, *, rules: str | None) -> dict:
    """The calculator's buys for these steps (its `buyback` case: jobs, the
    pool's seed, swaps, pokes, buys and group-1 announcements by `authority`,
    each at a round and a time), under the rulebook's parameters with
    `changed`: {"bought": [...], "refused": [...], "held_micro_usdc": int},
    with `observe_pool` the pool after every step too ("pool_states"). The
    supply is not compared, so the case starts from none. A step the case
    cannot take (a trade that would receive nothing) raises ValueError."""
    calculate, parameters, _ = changed_calculator(tuple(sorted((changed or {}).items())), rules=rules)
    inputs = {"lpt_supply_wei": "0", "steps": steps}
    if authority:
        inputs["authority"] = authority
    if observe_pool:
        inputs["observe_pool"] = True
    out = calculate("buyback", inputs, parameters, {})
    return {"bought": out["bought"], "refused": out["refused"], "held_micro_usdc": out["held_micro_usdc"],
            **({"pool_states": out["pool_states"]} if observe_pool else {})}


SPLIT = ("burn", "treasury", "validator")


def buyback_split(changed: dict[str, int] | None = None, *, rules: str | None) -> dict[str, int]:
    """The split in force for a run, in millionths: of what a buy takes, the
    share burned; of the rest, the treasury's and the validators' (R-25
    group 8, R-28), the rulebook's with a scenario's [deployment] `changed`."""
    values = changed_calculator(tuple(sorted((changed or {}).items())), rules=rules)[2]
    return {k: int(values[f"buyback_{k}_ppm"]) for k in SPLIT}


@cache
def credited(lpt_wei: int, changed: tuple[tuple[str, int], ...] = (), *, rules: str | None) -> dict[str, str] | None:
    """Where a buy of `lpt_wei` LPT puts what it does not burn, under the
    rulebook's parameters with `changed` (R-28 rule 1), from the calculator's
    ledger `buy` step: the treasury's amount is its balance after the step,
    the validators' V(R) and the nodes' N(R) are what the step adds to the
    round's bought LPT. None when the buy burns all it takes."""
    one = ledger({"lpt_supply_wei": str(lpt_wei)}, dict(changed), rules=rules)
    one.apply({"step": "1", "round": "1", "action": "buy", "usdc_micro_usdc": "0", "lpt_wei": str(lpt_wei)})
    out = one.result()
    bought = out["bought_wei"]["1"]
    got = {"treasury_wei": str(out["lpt_wei"]["Treasury"]), "validators_wei": str(bought["validators_wei"]),
           "nodes_wei": str(bought["nodes_wei"])}
    return got if any(int(v) for v in got.values()) else None


def paid_at(chain_round: int, fees: dict[str, int], stake_wei: dict[str, int], node: str, score: int,
            changed: dict[str, int] | None = None, *, rules: str | None) -> int:
    """The calculator's pay of one node's claim of a chain round with these
    fees and stakes, at the score the claim read (R-08, R-11: the score
    applied inside the one division)."""
    calculate, parameters, _ = changed_calculator(tuple(sorted((changed or {}).items())), rules=rules)
    nodes = [{"node": n, "fees_micro_usdc": str(fees.get(n, 0)), "stake_wei": str(stake_wei[n]),
              "score": str(score if n == node else SCORE)} for n in stake_wei]
    return int(calculate("round", {"round": str(chain_round - 1), "nodes": nodes}, parameters, {})["paid_wei"][node])


def scores(stakes: list[tuple[int, dict[str, int]]], steps: list[dict], changed: dict[str, int] | None = None,
           *, rules: str | None) -> dict:
    """The calculator's validators case (R-11, R-13): `stakes` gives each
    node's stake at the start of each chain round from that round on, as
    (chain round, {node: wei}); `steps` are opt_in, vote and observe steps,
    each with its `step` label and chain `round`. {"observed": [{"step",
    "members", "score"}], "refused": [{"step", "code"}]}, scores as int."""
    calculate, parameters, _ = changed_calculator(tuple(sorted((changed or {}).items())), rules=rules)
    out = calculate("validators", {"stakes": [{"from_round": str(r), "stake_wei": {n: str(v) for n, v in st.items()}}
                                              for r, st in stakes], "steps": steps}, parameters, {})
    return {"observed": [{**x, "score": int(x["score"])} for x in out["observed"]], "refused": out["refused"]}


def validator_pay(chain_round: int, members: dict[str, int], changed: dict[str, int] | None = None,
                  *, rules: str | None) -> dict:
    """R-10's two amounts for a chain round and each member's pay (R-14), the
    calculator's, for the round's members and their stakes at its start:
    {"validators_wei": int, "treasury_wei": int, "paid_wei": {member: int}}.
    What the division leaves goes to the treasury beside its own amount."""
    calculate, parameters, _ = changed_calculator(tuple(sorted((changed or {}).items())), rules=rules)
    shares = calculate("ceiling", {"round": str(chain_round - 1)}, parameters, {})
    paid = calculate("validator-pay", {"round": str(chain_round - 1),
                                       "members": [{"node": n, "stake_wei": str(v)} for n, v in members.items()]},
                     parameters, {})["paid_wei"] if members else {}
    return {"validators_wei": int(shares["validators_wei"]), "treasury_wei": int(shares["treasury_wei"]),
            "paid_wei": {n: int(paid[n]) for n in members}}
