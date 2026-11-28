"""The record's figures a rule defines, each the calculator's: for one chain
round's fees and stake, each node's kept fees (R-03) and eligible reward
(R-08), and what the stake cap and rounding leave of the nodes' part
(capped_wei, R-05, R-09, R-19).

It calls the calculator in calculator/ under the rulebook below and reads
nothing else: every way of running computes these figures here.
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


@cache
def calculator():
    try:
        sys.path.insert(0, str(ROOT / "calculator"))
        from reference import Parameters, calculate
        values = json.loads((ROOT / "vectors" / f"{RULEBOOK}.json").read_text())["parameters"]
    except (ImportError, OSError) as error:
        raise CalculatorMissing(f"the calculator or its examples are missing: {error}") from None
    return calculate, Parameters.from_strings(values), values


@cache
def changed_calculator(changed: tuple[tuple[str, int], ...]):
    """The calculator under the rulebook's parameters with these changed."""
    calculate, parameters, values = calculator()
    if not changed:
        return calculate, parameters, values
    from reference import Parameters
    values = {**values, **{k: str(v) for k, v in changed}}
    return calculate, Parameters.from_strings(values), values


def round_figures(chain_round: int, fees: dict[str, int], stake_wei: dict[str, int],
                  changed: dict[str, int] | None = None, tickets: dict[str, dict[int, int]] | None = None) -> dict:
    """The calculator's figures for a chain round with these fees and stakes,
    under the rulebook's parameters with `changed` (a scenario's [deployment],
    in force in every round the record holds), by node:
    {"capped_wei": str, "nodes": {node: {"kept": int, "eligible_wei": str}}}.
    A node's kept is split ticket by ticket, as R-03 floors each ticket's
    node amount: `tickets` gives each node's settled tickets as {gross: count}."""
    calculate, parameters, values = changed_calculator(tuple(sorted((changed or {}).items())))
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
            observe_pool: bool = False) -> dict:
    """The calculator's buys for these steps (its `buyback` case: jobs, the
    pool's seed, swaps, pokes, buys and group-1 announcements by `authority`,
    each at a round and a time), under the rulebook's parameters with
    `changed`: {"bought": [...], "refused": [...], "held_micro_usdc": int},
    with `observe_pool` the pool after every step too ("pool_states"). The
    supply is not compared, so the case starts from none. A step the case
    cannot take (a trade that would receive nothing) raises ValueError."""
    calculate, parameters, _ = changed_calculator(tuple(sorted((changed or {}).items())))
    inputs = {"lpt_supply_wei": "0", "steps": steps}
    if authority:
        inputs["authority"] = authority
    if observe_pool:
        inputs["observe_pool"] = True
    out = calculate("buyback", inputs, parameters, {})
    return {"bought": out["bought"], "refused": out["refused"], "held_micro_usdc": out["held_micro_usdc"],
            **({"pool_states": out["pool_states"]} if observe_pool else {})}


def buyback_split() -> dict[str, int]:
    """The deployment's shares of what a buy takes, in millionths: burned, to
    the treasury, to the validators (R-16). A scenario does not change them."""
    values = calculator()[2]
    return {k: int(values[f"buyback_{k}_ppm"]) for k in ("burn", "treasury", "validator")}


def paid_at(chain_round: int, fees: dict[str, int], stake_wei: dict[str, int], node: str, score: int,
            changed: dict[str, int] | None = None) -> int:
    """The calculator's pay of one node's claim of a chain round with these
    fees and stakes, at the score the claim read (R-08, R-11: the score
    applied inside the one division)."""
    calculate, parameters, _ = changed_calculator(tuple(sorted((changed or {}).items())))
    nodes = [{"node": n, "fees_micro_usdc": str(fees.get(n, 0)), "stake_wei": str(stake_wei[n]),
              "score": str(score if n == node else SCORE)} for n in stake_wei]
    return int(calculate("round", {"round": str(chain_round - 1), "nodes": nodes}, parameters, {})["paid_wei"][node])


def scores(stakes: list[tuple[int, dict[str, int]]], steps: list[dict], changed: dict[str, int] | None = None) -> dict:
    """The calculator's validators case (R-11, R-13): `stakes` gives each
    node's stake at the start of each chain round from that round on, as
    (chain round, {node: wei}); `steps` are opt_in, vote and observe steps,
    each with its `step` label and chain `round`. {"observed": [{"step",
    "members", "score"}], "refused": [{"step", "code"}]}, scores as int."""
    calculate, parameters, _ = changed_calculator(tuple(sorted((changed or {}).items())))
    out = calculate("validators", {"stakes": [{"from_round": str(r), "stake_wei": {n: str(v) for n, v in st.items()}}
                                              for r, st in stakes], "steps": steps}, parameters, {})
    return {"observed": [{**x, "score": int(x["score"])} for x in out["observed"]], "refused": out["refused"]}


def validator_pay(chain_round: int, members: dict[str, int], changed: dict[str, int] | None = None) -> dict:
    """R-10's two amounts for a chain round and each member's pay (R-14), the
    calculator's, for the round's members and their stakes at its start:
    {"validators_wei": int, "treasury_wei": int, "paid_wei": {member: int}}.
    What the division leaves goes to the treasury beside its own amount."""
    calculate, parameters, _ = changed_calculator(tuple(sorted((changed or {}).items())))
    shares = calculate("ceiling", {"round": str(chain_round - 1)}, parameters, {})
    paid = calculate("validator-pay", {"round": str(chain_round - 1),
                                       "members": [{"node": n, "stake_wei": str(v)} for n, v in members.items()]},
                     parameters, {})["paid_wei"] if members else {}
    return {"validators_wei": int(shares["validators_wei"]), "treasury_wei": int(shares["treasury_wei"]),
            "paid_wei": {n: int(paid[n]) for n in members}}
