"""The run record: the folder a run leaves, its readers, and the
reconciliation that gives its outcome (formats/README.md).

The record writes what the world read and what the acts were; the figures
a rule defines are figures.py's. Reconciliation is a function over what was
recorded, so a kept run folder can be reconciled again in seconds. This
module reads no chain, demo or running process.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import figures
import scenario
from world import ACTS, ADDRESS_ACTS, REASONS, SELL, VALIDATOR_ACTS, RoundRead, StakeAct

RECONCILED = "RECONCILED"
SETTLED_OVER_BOOKED = "SETTLED_OVER_BOOKED"
BOOKED_UNSETTLED = "BOOKED_UNSETTLED"
CALCULATOR_DIFFERS = "CALCULATOR_DIFFERS"
INCOMPLETE = "INCOMPLETE"
DRAIN_ROUNDS = 2  # a ticket is valid in its creation round and the two after (R-22)
REDEMPTION_RATE = "REDEMPTION_RATE"
# The winning tickets one app may send one node in a round before the
# warning: the unmodified node redeems one a pass, about 10 a round, and
# loses those it falls behind on to expiry.
TICKETS_A_ROUND = 8
# A delegator act on stake and rewards, as the calculator's ledger step: (step action, its fields from the line).
LEDGER_ACTS = {
    "bond": "bond", "unbond": "unbond", "rebond": "rebond", "transfer": "transfer",
    "withdraw-unbonded": "withdraw_unbonded", "withdraw-parts": "withdraw_parts",
    "withdraw-fees": "withdraw_fees", "claim": "claim", "set-cut": "set_cut", "set-fee-share": "set_fee_share",
}
# Acts that move no LPT or USDC in the ledger: offers and addresses are the simulator's own, and
# a vote or an opt-in reaches the ledger as the score its claim read.
NO_LEDGER_STEP = ("offer", "withdraw-offer", "publish", "clear", "opt-in", "vote", "stop", "start", "swap", "mint", SELL)

JOB = ("round", "who", "act", "capability", "to", "outcome", "booked_micro_usdc")
# A refused job's codes for which the node took no payment, so it books 0: Builder
# Core's failures before any runner is paid, and the node's capacity refusal.
NOT_TAKEN = ("no_offering", "no_capacity", "not_provisioned")
REFUSED_JOB = ("round", "who", "act", "capability", "to", "outcome", "code", "booked_micro_usdc")
ROUND = ("round", "chain_round", "fees_micro_usdc", "stake_wei", "capped_wei", "orchestrators", "apps",
         "carried_micro_usdc")
NODE = ("fees", "kept", "stake_wei", "eligible_wei", "cost", "fee_share_millionths", "stake_share_millionths",
        "minted_wei", "tickets_micro_usdc")
# A node's offers in force at the round's end and its switches in the round; a record from before them has neither.
NODE_WITH_OFFERS = NODE + ("offers", "switches")
APP = ("booked", "settled", "unserved")
# A file with validators adds these at the end of each round line and each of its nodes.
VALIDATED_ROUND = ROUND + ("members", "validator_pay")
VALIDATED_NODE = NODE + ("score",)
VALIDATOR_PAY = ("validators_wei", "treasury_wei", "paid_wei")
# A node whose entry gives cash_micro_usdc has `cash` as its last key: what its
# payout received in the round, the LPT it sold and what the sales brought, its
# cash at the round's end, and its LPT on hand.
CASH = ("received", "sold_wei", "sales", "held", "lpt_wei")
REASON_OF = {"claim": "due", "withdraw-parts": "due", "withdraw-unbonded": "due", SELL: "holds_lpt", "swap": "holds_lpt",
             "withdraw-offer": "short", "unbond": "short"}  # the reason a cash-led operator takes each act for
# A sale at the file's stated price, and the reason leave_when_short took it;
# with buys on schedule its sale is a `swap` of its LPT to the pool.
SELL_LINE = ("round", "who", "act", "lpt_wei", "price_micro_usdc", "outcome", "usdc_out_micro_usdc", "reason")
RUN = ("name", "way", "seed", "rounds", "first_chain_round", "started_utc", "pins", "rulebook", "deployment",
       "orchestrators", "strategies", "stand_ins", "changed_parameters", "accounts", "explorer", "outcome")
# After explorer, keys a record from before them lacks: warnings, read as [] without it, the
# buyback after the drain (a file's [buyback]), null when none ran, in a file with validators,
# voted: each vote the chain's Scores took (its Voted events), as {chain_round, node, target, score};
# null without a chain; and, with [[faults]] only, faults.
LATER = ("warnings", "buyback", "voted", "faults")
WARNING = ("code", "name", "detail")
VOTED = ("chain_round", "node", "target", "score")
BUYBACK = ("pool_usdc_micro_usdc", "pool_lpt_wei", "split_millionths", "held_before_micro_usdc", "steps",
           "held_after_micro_usdc")
BUYBACK_STEP = ("action", "chain_round", "time", "refused", "bought")
# With buys on schedule: each step's file round (null at setup and in the round
# after the last), its block and transaction index (null in a world without
# blocks), and for a buy the tickets settled before it in its chain round.
SCHEDULED_STEP = ("action", "round", "chain_round", "time", "block", "index", "refused", "bought")
SCHEDULED_BUY = SCHEDULED_STEP + ("tickets_before",)
# A round line's `market`, with buys on schedule: the pool's reserves and spot
# price after the round's market step, the buy (or its refusal), the poke's
# refusal, and the network's USDC held after the buy.
ROUND_WITH_MARKET = ROUND + ("market",)
MARKET = ("usdc_micro_usdc", "lpt_wei", "spot_micro_usdc", "buy", "refused", "poke_refused", "held_micro_usdc")
MARKET_BUY = ("twap_x112", "usdc_in_micro_usdc", "lpt_out_wei", "burned_wei")
# A trader's act: what it sends, where it was mined, and what it received.
TRADE_ACTS = {"swap": (("usdc_micro_usdc",), ("lpt_wei",)), "mint": (("usdc_micro_usdc", "lpt_wei"),)}
WHERE = ("chain_round", "time", "block", "index")
RECEIVED = {"usdc_micro_usdc": "lpt_out_wei", "lpt_wei": "usdc_out_micro_usdc"}
ANNOUNCE = ("round", "who", "act", "group", "values", "counts_from_round", "outcome")
BUYBACK_ACTIONS = ("seed", "poke", "buy")  # what a live run's buyback holds, in order
BOUGHT = ("usdc_in_micro_usdc", "lpt_out_wei", "burned_wei", "max_in_micro_usdc", "twap_x112")
# A buy's last key, after `bought` (and with buys on schedule, `tickets_before`):
# where what it bought and did not burn went (R-28), present only when that is
# above 0; a record from before it has no key. Under a candidate that bonds,
# what it bonded to each node too, by node (BONDED), present only then.
CREDITED = ("treasury_wei", "validators_wei", "nodes_wei")
BONDED = "bonded_wei"
WEI = re.compile(r"[0-9]{1,78}")  # a uint256 in decimal
EXPLORER = ("block", "chain_block", "names", "rounds")
EXPLORER_ROUND = ("fees_micro_usdc", "stake_wei", "eligible_wei", "capped_wei", "fee_share_ppm", "stake_share_ppm")
CHANGED = ("name", "value", "rulebook", "counts_from_chain_round")
ANNOUNCED = CHANGED + ("announced_chain_round",)  # a change in time, by [[announcements]]
# A fault's act lines: an orchestrator's node stopped and started, the keeper stopped
# for its late blocks; each with the fault's rounds as the file gives them.
FAULT_LINES = {scenario.NODE_SERVICE: ("round", "who", "act", "service", "from_round", "back_round", "outcome"),
               scenario.KEEPER_SERVICE: ("round", "who", "act", "service", "from_round", "late_blocks", "outcome")}
FAULT_ACTS = ("stop", "start")
# A node's address published or cleared on the Registry (R-01): the URI it
# published, the block its receipt was mined in (both null without a chain),
# and the file round in which the directory and every app first showed the
# change: the line's own round.
ADDRESS_LINES = {"publish": ("round", "who", "act", "uri", "block", "seen_round", "outcome"),
                 "clear": ("round", "who", "act", "block", "seen_round", "outcome")}
KEEPER_NAME = "Keeper"  # who a keeper fault's line names: the run's own account
# run.json's `faults`, one entry per [[faults]] entry in the file's order (a record
# of a file without faults has no key).
ORCHESTRATOR_FAULT = ("service", "node", "from_round", "back_round", "stopped_chain_round", "started_chain_round",
                      "stopped_block", "started_block", "candidates", "dropped", "cohort", "by_state")
KEEPER_FAULT = ("service", "from_round", "stopped_chain_round", "stopped_block", "started_block", "length_blocks",
                "late_blocks")
COHORT_TICKET = ("app", "sig", "face_micro_usdc", "created_chain_round", "state", "settled_block", "settled_by")
# A cohort ticket's end: a FeeSettled while the node was down, one after its
# restart, none through the drain and expired (R-22) by the restart, or none
# though still valid at the restart.
STATES = ("settled_down", "settled_late", "lost", "unresolved")
VALID_ROUNDS = 2  # a ticket created in chain round c can settle through c + 2 (R-22)
# What a stake act that succeeded carries beyond its arguments, read from its transaction.
# A claim's score is the one it was paid at (R-11); a record from before has none, every score being 10^6.
RESULTS = {"claim": ("minted_wei", "score"), "withdraw-parts": ("received_wei",)}
OUTCOME = ("code", "round", "detail")


class RecordError(Exception):
    """A record that is not in the frozen format."""


def keys(what: str, got: dict, want: tuple) -> None:
    if not isinstance(got, dict) or tuple(got) != want:
        raise RecordError(f"{what}: keys {list(got) if isinstance(got, dict) else got!r}, expected {list(want)}")


# --- lines ----------------------------------------------------------------------

def job_line(round_: int, act, outcome: str, code: str | None, booked: int) -> dict:
    line = {"round": round_, "who": act.who, "act": "job", "capability": act.capability, "to": act.to,
            "outcome": outcome}
    if outcome != "succeeded":
        line["code"] = code
    line["booked_micro_usdc"] = booked
    return line


def stake_line(round_: int, act: StakeAct, outcome: str, code: str | None, results: dict | None = None) -> dict:
    """An act on stake, rewards, a node's terms or its offers: its arguments
    by ACTS' names (wei as decimal strings), its outcome, the door's code when
    refused, and what RESULTS names when it succeeded."""
    line = {"round": round_, "who": act.who, "act": act.act}
    for key in ACTS[act.act]:
        value = act.args[key]
        line[key] = str(value) if key.endswith("_wei") else value
    line["outcome"] = outcome
    if outcome != "succeeded":
        line["code"] = code
    else:
        for key in RESULTS.get(act.act, ()):
            value = (results or {})[key]
            line[key] = str(value) if key.endswith("_wei") else value
    if act.reason is not None:
        line["reason"] = act.reason
    return line


def sell_line(round_: int, act: StakeAct, price: int, received: int) -> dict:
    """A sale of whole LPT at the file's stated price: what it sold, the
    price, and what it received, with its reason."""
    return {"round": round_, "who": act.who, "act": SELL, "lpt_wei": str(act.args["lpt_wei"]), "price_micro_usdc": price,
            "outcome": "succeeded", "usdc_out_micro_usdc": received, "reason": act.reason}


def announce_line(a: scenario.Announcement, outcome: str, code: str | None) -> dict:
    """The authority's announcement of one group: its values in R-25's order
    and the file round it counts from."""
    line = {"round": a.round, "who": "G", "act": "announce", "group": a.group, "values": list(a.values),
            "counts_from_round": a.counts_from_round, "outcome": outcome}
    if outcome != "succeeded":
        line["code"] = code
    return line


def fault_line(round_: int, f: scenario.Fault, act: str) -> dict:
    """A fault's act at step 1 of the file's round: an orchestrator's node
    stopped or started, or the keeper stopped for its late blocks (and
    started again within the round); the fault's rounds as the file gives them."""
    line = {"round": round_, "who": f.node if f.service == scenario.NODE_SERVICE else KEEPER_NAME, "act": act,
            "service": f.service, "from_round": f.from_round}
    if f.service == scenario.NODE_SERVICE:
        line["back_round"] = f.back_round
    else:
        line["late_blocks"] = f.late_blocks
    line["outcome"] = "succeeded"
    return line


def address_line(round_: int, who: str, act: str, uri: str | None, block: int | None, seen_round: int) -> dict:
    """A node's address published or cleared in the file's round: its URI
    (for a publication), the block its receipt was mined in and the round it
    was first seen in; null where the world has no chain."""
    line = {"round": round_, "who": who, "act": act}
    if act == "publish":
        line["uri"] = uri
    line.update(block=block, seen_round=seen_round, outcome="succeeded")
    return line


def fault_lines(s: scenario.Scenario, round_: int) -> list[tuple[scenario.Fault, str]]:
    """The faults' acts at step 1 of the file's round: each node coming back
    first, then each stopping, each in the file's order."""
    return ([(f, "start") for f in s.faults if f.service == scenario.NODE_SERVICE and f.back_round == round_]
            + [(f, "stop") for f in s.faults if f.from_round == round_])


def cohort(candidates: list[dict], settled: dict[str, dict], stopped_block: int, started_block: int,
           started_chain_round: int) -> tuple[list[str], list[dict]]:
    """A stopped node's cohort: of the candidates (its redeemer database's
    unredeemed tickets at the stop, each {app, sig, face_micro_usdc,
    created_chain_round}), those with no FeeSettled at or before the stop
    block, each with its end. `settled` is every FeeSettled of the node by
    ticket signature, {block, by}, `by` "node". A FeeSettled after the stop
    block and at or before the block the node was started at is
    `settled_down`; after it, `settled_late`; with none, a ticket whose
    creation round + 2 is before the restart's chain round is `lost`
    (R-22), else `unresolved`. The dropped candidates' signatures, and the
    cohort."""
    dropped, out = [], []
    for x in candidates:
        got = settled.get(x["sig"])
        if got is not None and got["block"] <= stopped_block:
            dropped.append(x["sig"])
            continue
        if got is not None:
            state = "settled_down" if got["block"] <= started_block else "settled_late"
        else:
            state = "lost" if x["created_chain_round"] + VALID_ROUNDS < started_chain_round else "unresolved"
        out.append({"app": x["app"], "sig": x["sig"], "face_micro_usdc": x["face_micro_usdc"],
                    "created_chain_round": x["created_chain_round"], "state": state,
                    "settled_block": got["block"] if got else None, "settled_by": got["by"] if got else None})
    return dropped, out


def by_state(tickets: list[dict]) -> dict[str, dict[str, int]]:
    """A cohort's micro-USDC by state and app, each state the cohort has."""
    out: dict[str, dict[str, int]] = {}
    for x in tickets:
        mine = out.setdefault(x["state"], {})
        mine[x["app"]] = mine.get(x["app"], 0) + x["face_micro_usdc"]
    return {k: dict(sorted(out[k].items())) for k in STATES if k in out}


def lost_faces(run: dict) -> dict[tuple[str, str], int]:
    """The faces of every lost cohort ticket, by app and node."""
    out: dict[tuple[str, str], int] = {}
    for f in run.get("faults") or []:
        for x in f.get("cohort") or []:
            if x["state"] == "lost":
                out[(x["app"], f["node"])] = out.get((x["app"], f["node"]), 0) + x["face_micro_usdc"]
    return out


def trade_line(round_: int, who: str, trade: scenario.Trade, where: dict, received: dict) -> dict:
    """A trader's act: `swap` or `mint` with what it sends, where it was mined
    (chain round, block time, block, transaction index; block and index null
    without a chain), and for a swap what it received."""
    line = {"round": round_, "who": who, "act": trade.act, **trade.inputs(), **{k: where[k] for k in WHERE},
            "outcome": "succeeded"}
    line.update(received)
    return line


def sales_of(acts: list[dict], names: set[str]) -> list[dict]:
    """The sale lines of the operators named, whichever act they are: a
    `sell` at the file's stated price, or a `swap` of LPT to the test pool.
    The reader, the cash rollups and the reconciler each take an operator's
    sales from here."""
    return [a for a in acts if a["act"] in (SELL, "swap") and a["who"] in names]


def trade_received(case: list[dict], calc: dict, j: int, line: dict) -> dict:
    """What the j-th trade of the buyback case, a swap, received: the pool's
    reserve it took from, before the trade less after, from the case's pool
    after each step."""
    pools = {p["step"]: p for p in calc["pool_states"]}
    labels = [x["step"] for x in case]
    before, after = pools[labels[labels.index(f"trade-{j}") - 1]], pools[f"trade-{j}"]
    if "usdc_micro_usdc" in line:
        return {"lpt_out_wei": str(int(before["lpt_wei"]) - int(after["lpt_wei"]))}
    return {"usdc_out_micro_usdc": int(before["usdc_micro_usdc"]) - int(after["usdc_micro_usdc"])}


def share(part: int, total: int) -> int | None:
    """A share in millionths, floored, as the explorer computes it; null when the total is 0."""
    return part * scenario.MILLION // total if total else None


def changed_parameters(s: scenario.Scenario, counts_from: int) -> list[dict]:
    """run.json's changed parameters: each value [deployment] changes, the
    rulebook's beside it, and the chain round it counts from."""
    rulebook = scenario.rulebook_parameters() if s.deployment else {}
    return [{"name": k, "value": v, "rulebook": rulebook[k], "counts_from_chain_round": counts_from}
            for k, v in s.deployment.items()]


def calendar_parameters(s: scenario.Scenario, first_chain_round: int) -> list[dict]:
    """run.json's changed parameters of [[announcements]]: each name an entry
    gives, the rulebook's value beside it, the chain round it was announced
    in and the one it counts from."""
    rulebook = scenario.rulebook_parameters() if s.announcements else {}
    return [{"name": k, "value": v, "rulebook": rulebook[k], "counts_from_chain_round": first_chain_round + a.counts_from_round - 1,
             "announced_chain_round": first_chain_round + a.round - 1} for a in s.announcements for k, v in a.named]


# The deployment manifest's stand-ins that describe the demos alone, true of no simulator run.
DEMO_STAND_INS = ("A second Buyback and TestPool", "Tickets signed and redeemed by the demo", "Scripted validators")


def manifest_stand_ins(s: scenario.Scenario, listed: list[str]) -> list[str]:
    """Of the deployment manifest's stand-ins (`listed`, by name), those true
    of a live run of the file: never the demos' own; the test pool, its
    buyback values and the moved time only with [buyback]; the tiny model
    only with a gateway app; G only when the run makes its key, for a
    [deployment] or announcements; the three seats only with validators and
    the deployment's set size."""
    sized = "validator_set_size" in s.deployment or any(k == "validator_set_size" for a in s.announcements for k, _ in a.named)
    when = {"TestPool": bool(s.buyback), "The deployment's buyback values": bool(s.buyback), "Moved time": bool(s.buyback),
            "Tiny model": bool(s.gateway_apps), "G, the governance stand-in": bool(s.deployment or s.announcements),
            "ValidatorSetSize 3": any(o.validator for o in s.orchestrators) and not sized}
    return [x for x in listed if x not in DEMO_STAND_INS and when.get(x, True)]


def stand_ins(s: scenario.Scenario) -> list[str]:
    """Each changed parameter, and the test pool's seed, as run.json lists them among the stand-ins."""
    rulebook = scenario.rulebook_parameters() if s.deployment else {}
    out = [f"{k} {v}, not the rulebook's {rulebook[k]} ([deployment])" for k, v in s.deployment.items()]
    if any(o.switch_cost_micro_usdc for o in s.orchestrators):
        out.append("switch_cost_micro_usdc, the file's assumed cost of serving another capability")
    if any(f.service == scenario.NODE_SERVICE for f in s.faults):
        out.append(DOWN_STAND_IN)
    if s.buyback:
        b = s.buyback
        out.append(f"The test pool seeded with {b.pool_usdc_micro_usdc:,} micro-USDC and {b.pool_lpt:,} LPT,"
                   f" {price(b.pool_usdc_micro_usdc, b.pool_lpt)} USDC per LPT, for a market's price and depth"
                   " ([buyback]): the LPT the buy takes and burns follows from it")
    if any(o.validator for o in s.orchestrators):
        out.append(OBSERVED_STAND_IN)
    out += [f"{o.name} fails {o.fail_millionths:,} millionths of the jobs sent to it, drawn per job: the simulator's"
            " launcher around the runner example fails the job after the node took its payment"
            for o in s.orchestrators if o.fail_millionths]
    out += [f"{o.name}'s operator starts with {o.cash_micro_usdc:,} micro-USDC of working capital (cash_micro_usdc): its"
            " cash is the simulator's bookkeeping, what the ledger pays its payout in a redemption, less its costs, plus"
            " its sales; a fee pot, unsold LPT and LPT still unbonding are not cash" for o in s.orchestrators
            if o.cash_micro_usdc is not None]
    if any(o.cash_micro_usdc is not None for o in s.orchestrators):
        out.append(CASH_TIMING_STAND_IN)
    if s.lpt_price_micro_usdc is not None:
        out.append(f"LPT is sold at a stated price of {s.lpt_price_micro_usdc:,} micro-USDC per LPT"
                   " (lpt_price_micro_usdc): no pool trade and no ledger step")
    return out


def warnings(s: scenario.Scenario, way: str) -> list[dict]:
    """run.json's warnings, from the file before round 1; a warning never
    changes the outcome. REDEMPTION_RATE: for each app and node, at its worst
    round, the most winning tickets the file's demand could send that node,
    above TICKETS_A_ROUND. In each round each capability's most jobs, its
    base plus v (for a gateway app, times its steps), are times the offer's
    whole faces: on the node lowest_price names, or for any other route on
    every node offering it, the whole demand on each (an upper bound: one
    round's draws may send every job to one). From the starting offers, at
    the deployment's near-certain odds."""
    import strategies
    import world
    view = world.View(1, world.offers_of(s))
    faces = {o.name: {x.capability: x.faces for x in o.offers} for o in s.orchestrators}
    worst: dict[tuple[str, str], tuple[int, int]] = {}
    for r in range(1, s.rounds + 1):
        for app in s.apps:
            load: dict[str, int] = {}
            for capability, base in app.demand_at(r).items():
                most = (base + base * app.vary_millionths // scenario.MILLION) * app.steps
                if app.route == "lowest_price":
                    named = strategies.lowest_price(view, capability, 1, None)
                    nodes = [named[0]] if named else []
                else:
                    nodes = [n for n in faces if capability in faces[n]]
                for n in nodes:
                    load[n] = load.get(n, 0) + most * faces[n][capability]
            for n, tickets in load.items():
                if tickets > worst.get((app.name, n), (0, 0))[0]:
                    worst[(app.name, n)] = (tickets, r)
    fast = " The fast way does not apply this limit: it settles every ticket." if way == "fast" else ""
    return [{"code": REDEMPTION_RATE, "name": app.name,
             "detail": f"up to {tickets} winning tickets to {n} in round {r}, above {TICKETS_A_ROUND} a round: a potential"
                       " load from the file's starting offers and demand, under the deployment's near-certain odds. The"
                       " unmodified node redeems about 10 a round from one payer and loses those above it to expiry."
                       + fast}
            for app in s.apps for n in faces for tickets, r in [worst.get((app.name, n), (0, 0))]
            if tickets > TICKETS_A_ROUND]


OBSERVED_STAND_IN = ("What a validator observes: for each node and ended round, the jobs the apps sent it and how many"
                     " it failed, as the apps recorded them, a job it refused for lack of capacity before any payment"
                     " counted as sent and not failed; nothing else (the simulator's, not a rule)")
# The same stand-in as a record made before a capacity refusal stopped counting as a failure gives it.
OBSERVED_STAND_IN_BEFORE = ("What a validator observes: for each node and ended round, the jobs the apps sent it and how"
                            " many did not succeed, as the apps recorded them; nothing else (the simulator's, not a rule)")
CASH_TIMING_STAND_IN = ("An operator's costs (cost_micro_usdc) are paid in the round of its jobs, and what a ticket pays"
                        " its payout counts as cash in the round the job was sent")
DOWN_STAND_IN = ("A down node's offers leave every view at once, so no job is sent to it: a real app may first"
                 " fail a job before discovery drops the node ([[faults]])")


def price(micro_usdc: int, lpt: int) -> str:
    """USDC per whole LPT, to the millionth, floored."""
    v = micro_usdc // lpt
    return f"{v // 10**6:,}.{v % 10**6:06d}"


def jobs_of(acts: list[dict]) -> list[dict]:
    return [a for a in acts if a["act"] == "job"]


def switches(acts: list[dict], node: str) -> list[dict]:
    """A node's switches among a round's acts: each capability it withdrew
    and did not offer again in the round, paired in the record's order with
    each capability it offered that it did not withdraw in the round. An
    offer and a withdrawal of the same capability is a change of price; an
    offer alone adds a capability, and a withdrawal alone drops one."""
    done = [a for a in acts if a["who"] == node and a["outcome"] == "succeeded" and a["act"] in ("offer", "withdraw-offer")]
    gone = [a["capability"] for a in done if a["act"] == "withdraw-offer"]
    came = [a["capability"] for a in done if a["act"] == "offer"]
    return [{"from": f, "to": to} for f, to in zip([c for c in gone if c not in came], [c for c in came if c not in gone])]


def offers_in_force(s: scenario.Scenario, acts: list[dict], round_: int) -> dict[str, dict[str, dict]]:
    """Each node's offers at the end of the file's round, as the acts give
    them: the file's offers from the round it enters, with every offer and
    withdraw-offer that succeeded applied in the record's order. None before
    a node enters."""
    out = {o.name: {x.capability: {"price_micro_usdc": x.price_micro_usdc, "capacity": x.capacity} for x in o.offers}
           for o in s.orchestrators if o.enter_round <= round_}
    for a in acts:
        if a["round"] > round_ or a["outcome"] != "succeeded" or a["act"] not in ("offer", "withdraw-offer"):
            continue
        mine = out.setdefault(a["who"], {})
        if a["act"] == "offer":
            mine[a["capability"]] = {"price_micro_usdc": a["price_micro_usdc"], "capacity": a["capacity"]}
        else:
            mine.pop(a["capability"], None)
    return {n: dict(sorted(v.items(), key=lambda kv: kv[0].encode())) for n, v in out.items()}


def round_line(s: scenario.Scenario, round_: int, read: RoundRead, acts: list[dict], carried: int,
               held: dict[str, int] | None = None) -> dict:
    """A round's line of rounds.jsonl: what was read of its chain round, the
    calculator's figures for those fees and stakes, and the round's acts.
    `cost` is the jobs served at the file's cost of a job, and each switch
    at the node's switch_cost_micro_usdc. A node whose entry gives
    cash_micro_usdc ends with `cash`: what the world read it received and
    holds in LPT, its sale lines of the round summed, and `held`, its cash at
    the end of the round before (`held`, by node; its entry's before its
    first line) plus received, less cost, plus sales."""
    calc = figures.round_figures(read.chain_round, read.fees_micro_usdc, read.stake_wei, s.in_force(round_),
                                 read.tickets_micro_usdc, rules=s.candidate)
    jobs_by_app: dict[str, list[dict]] = {}  # the round's jobs by app, its served jobs by node, its acts by who
    served_by_node: dict[str, list[dict]] = {}
    by_who: dict[str, list[dict]] = {}
    for a in acts:
        if a["round"] != round_:
            continue
        by_who.setdefault(a["who"], []).append(a)
        if a["act"] == "job":
            jobs_by_app.setdefault(a["who"], []).append(a)
            if a["outcome"] == "succeeded":
                served_by_node.setdefault(a["to"], []).append(a)
    total_fees, total_stake = sum(read.fees_micro_usdc.values()), sum(read.stake_wei.values())
    orchestrators = {}
    for o in s.orchestrators:
        served = served_by_node.get(o.name, ())
        costs = {x.capability: x.cost_micro_usdc for x in o.offers + o.may_offer}
        moved = switches(by_who.get(o.name, ()), o.name)
        orchestrators[o.name] = {"fees": read.fees_micro_usdc.get(o.name, 0), "kept": calc["nodes"][o.name]["kept"],
                                 "stake_wei": str(read.stake_wei[o.name]),
                                 "eligible_wei": calc["nodes"][o.name]["eligible_wei"],
                                 "cost": sum(costs[a["capability"]] for a in served) + len(moved) * o.switch_cost_micro_usdc,
                                 "fee_share_millionths": share(read.fees_micro_usdc.get(o.name, 0), total_fees),
                                 "stake_share_millionths": share(read.stake_wei[o.name], total_stake),
                                 "minted_wei": str(read.minted_wei.get(o.name, 0)),
                                 "tickets_micro_usdc": {str(g): c for g, c in
                                                        sorted(read.tickets_micro_usdc.get(o.name, {}).items())}}
        if read.offers is not None:
            orchestrators[o.name]["offers"] = {c: {"price_micro_usdc": p, "capacity": k} for c, (p, k) in
                                               sorted(read.offers.get(o.name, {}).items(), key=lambda kv: kv[0].encode())}
            orchestrators[o.name]["switches"] = moved
    apps = {}
    for app in s.apps:
        booked = {}
        mine = jobs_by_app.get(app.name, ())
        for a in mine:
            booked[a["capability"]] = booked.get(a["capability"], 0) + a["booked_micro_usdc"]
        settled = {n: v for n, v in read.settled_micro_usdc.get(app.name, {}).items() if v}
        apps[app.name] = {"booked": booked, "settled": settled,
                          "unserved": sum(1 for a in mine if a["outcome"] != "succeeded")}
    line = {"round": round_, "chain_round": read.chain_round,
            "fees_micro_usdc": sum(o["fees"] for o in orchestrators.values()),
            "stake_wei": str(sum(read.stake_wei.values())), "capped_wei": calc["capped_wei"],
            "orchestrators": orchestrators, "apps": apps, "carried_micro_usdc": carried}
    if read.market is not None:
        line["market"] = read.market
    if read.scores is not None:
        for n, o in orchestrators.items():
            o["score"] = read.scores[n]
        pay = read.validator_pay
        line["members"] = list(read.members)
        line["validator_pay"] = {"validators_wei": str(pay["validators_wei"]), "treasury_wei": str(pay["treasury_wei"]),
                                 "paid_wei": {m: str(v) for m, v in pay["paid_wei"].items()}}
    for o in s.orchestrators:
        if o.cash_micro_usdc is not None:
            got = (read.cash or {}).get(o.name, {"received": 0, "lpt_wei": 0})
            sold = [a for a in sales_of(acts, {o.name}) if a["round"] == round_]
            sales = sum(a["usdc_out_micro_usdc"] for a in sold)
            before = (held or {}).get(o.name, o.cash_micro_usdc)
            orchestrators[o.name]["cash"] = {"received": got["received"], "sold_wei": str(sum(int(a["lpt_wei"]) for a in sold)),
                                             "sales": sales, "held": before + got["received"] - orchestrators[o.name]["cost"] + sales,
                                             "lpt_wei": str(got["lpt_wei"])}
    return line


def check_act(line: dict) -> None:
    if not isinstance(line, dict) or line.get("outcome") not in ("succeeded", "refused"):
        raise RecordError(f"an act line's outcome: {line!r}")
    act = line.get("act")
    if act == "job":
        keys("a job line", line, REFUSED_JOB if line["outcome"] != "succeeded" else JOB)
        if line.get("code") in NOT_TAKEN and line["booked_micro_usdc"]:
            raise RecordError(f"a job refused {line['code']} books {line['booked_micro_usdc']}: the node took no payment")
        return
    if act == "announce":
        keys("an announce line", line, ANNOUNCE + (("code",) if line["outcome"] != "succeeded" else ()))
        if line["group"] not in scenario.GROUP_NUMBERS or not all(isinstance(v, int) for v in line["values"]):
            raise RecordError(f"an announce line's group or values: {line!r}")
        return
    if act in FAULT_ACTS and line.get("service") in FAULT_LINES:
        keys(f"a {act} line", line, FAULT_LINES[line["service"]])
        if line["service"] == scenario.KEEPER_SERVICE and act != "stop":
            raise RecordError(f"a keeper fault's line is a stop: {line!r}")
        return
    if act in ADDRESS_ACTS:
        keys(f"a {act} line", line, ADDRESS_LINES[act])
        whole = lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 1  # noqa: E731
        # With a chain, a block and (for a publication) the URI; without one, neither.
        live = line["block"] is not None
        if (line["outcome"] != "succeeded" or not whole(line["round"]) or not whole(line["seen_round"])
                or line["seen_round"] != line["round"]
                or (live and not whole(line["block"]))
                or (act == "publish" and (line["uri"] is None if live else line["uri"] is not None))
                or (act == "publish" and live and not (isinstance(line["uri"], str) and line["uri"] != ""))):
            raise RecordError(f"a {act} line's values: {line!r}")
        return
    if act in TRADE_ACTS:
        for sends in TRADE_ACTS[act]:
            got = tuple(k for k in line if k in ("usdc_micro_usdc", "lpt_wei"))
            if got == sends:
                received = (RECEIVED[sends[0]],) if act == "swap" else ()
                # An operator's sale to the pool: a swap of its LPT, with its reason last.
                sale = ("reason",) if act == "swap" and sends == ("lpt_wei",) and "reason" in line else ()
                keys(f"a {act} line", line, ("round", "who", "act", *sends, *WHERE, "outcome", *received, *sale))
                if sale:
                    count = lambda v, least: isinstance(v, int) and not isinstance(v, bool) and v >= least  # noqa: E731
                    lpt = line["lpt_wei"]
                    # It succeeded (a sale that would receive nothing stops the run), sells whole LPT, receives
                    # USDC, and is made without a chain: an operator's cash is the fast way's alone.
                    if (line["reason"] != "holds_lpt" or line["outcome"] != "succeeded"
                            or not (isinstance(lpt, str) and WEI.fullmatch(lpt)) or not int(lpt) or int(lpt) % scenario.LPT_WEI
                            or not count(line["usdc_out_micro_usdc"], 1) or not count(line["round"], 1)
                            or not count(line["chain_round"], 1) or not count(line["time"], 1)
                            or line["block"] is not None or line["index"] is not None):
                        raise RecordError(f"a sale to the pool: whole LPT, succeeded, receiving USDC, with no block: {line!r}")
                return
        raise RecordError(f"a {act} line sends {line!r}")
    if act == SELL:
        keys("a sell line", line, SELL_LINE)
        count = lambda v, least: isinstance(v, int) and not isinstance(v, bool) and v >= least  # noqa: E731
        if (line["outcome"] != "succeeded" or not (isinstance(line["lpt_wei"], str) and WEI.fullmatch(line["lpt_wei"]))
                or int(line["lpt_wei"]) % scenario.LPT_WEI or not int(line["lpt_wei"]) or not count(line["price_micro_usdc"], 1)
                or line["reason"] != "holds_lpt"
                or line["usdc_out_micro_usdc"] != int(line["lpt_wei"]) * line["price_micro_usdc"] // scenario.LPT_WEI
                or not count(line["usdc_out_micro_usdc"], 1)):
            raise RecordError(f"a sell line: whole LPT at its price, receiving the floor of their product: {line!r}")
        return
    if act not in ACTS:
        raise RecordError(f"an act line's act: {act!r}")
    tail = ("code",) if line["outcome"] != "succeeded" else RESULTS.get(act, ())
    if act == "claim" and "score" not in line:
        tail = tail[:-1] if tail[-1:] == ("score",) else tail  # a record from before scores
    if "reason" in line:
        if line["reason"] not in REASONS:
            raise RecordError(f"a {act} line's reason: {line['reason']!r}")
        tail += ("reason",)
    keys(f"a {act} line", line, ("round", "who", "act", *ACTS[act], "outcome", *tail))
    for key in (*ACTS[act], *(k for k in tail if k != "reason")):
        value = line[key]
        if key.endswith(("_millionths", "_micro_usdc")) or key == "capacity":
            good = isinstance(value, int) and not isinstance(value, bool) and value >= (1 if key != "cut_millionths"
                                                                                        and key != "kept_millionths" else 0)
        elif key.endswith("_wei"):
            good = isinstance(value, str) and value.isdigit()
        elif key == "earned_round":
            good = isinstance(value, int) and not isinstance(value, bool) and value > 0
        elif key == "score":
            good = isinstance(value, int) and not isinstance(value, bool) and value >= 0
        elif key == "earned_rounds":
            good = isinstance(value, list) and value and all(isinstance(v, int) and not isinstance(v, bool) and v > 0
                                                              for v in value)
        else:
            good = isinstance(value, str) and value != ""
        if not good:
            raise RecordError(f"a {act} line's {key}: {value!r}")


def check_round(line: dict) -> None:
    validated = "members" in line
    keys("a round line", line, ROUND + (("market",) if "market" in line else ()) + (VALIDATED_ROUND[len(ROUND):]
                                                                                    if validated else ()))
    if "market" in line:
        keys(f"round {line['round']} market", line["market"], MARKET)
        if line["market"]["buy"] is not None:
            keys(f"round {line['round']} market buy", line["market"]["buy"], MARKET_BUY)
    if validated:
        keys(f"round {line['round']} validator_pay", line["validator_pay"], VALIDATOR_PAY)
        if not (isinstance(line["members"], list) and all(m in line["orchestrators"] for m in line["members"])):
            raise RecordError(f"round {line['round']}: members {line['members']!r} are not nodes of the line")
        if set(line["validator_pay"]["paid_wei"]) != set(line["members"]):
            raise RecordError(f"round {line['round']}: validator pay of {sorted(line['validator_pay']['paid_wei'])},"
                              f" its members {line['members']}")
    for name, node in line["orchestrators"].items():
        keys(f"round {line['round']} node {name}", node, (NODE_WITH_OFFERS if "offers" in node else NODE)
             + (("score",) if validated else ()) + (("cash",) if "cash" in node else ()))
        if "cash" in node:
            cash = node["cash"]
            keys(f"round {line['round']} node {name} cash", cash, CASH)
            whole = lambda v, least: isinstance(v, int) and not isinstance(v, bool) and v >= least  # noqa: E731
            if not (whole(cash["received"], 0) and whole(cash["sales"], 0) and isinstance(cash["held"], int)
                    and not isinstance(cash["held"], bool)
                    and all(isinstance(cash[k], str) and WEI.fullmatch(cash[k]) for k in ("sold_wei", "lpt_wei"))):
                raise RecordError(f"round {line['round']} node {name}: cash {cash!r}")
        if validated and not (isinstance(node["score"], int) and 0 <= node["score"]):
            raise RecordError(f"round {line['round']} node {name}: score {node['score']!r}")
        tickets = node["tickets_micro_usdc"]
        if not isinstance(tickets, dict) or not all(isinstance(g, str) and g.isdigit() and int(g) > 0 and isinstance(c, int)
                                                    and not isinstance(c, bool) and c > 0 for g, c in tickets.items()):
            raise RecordError(f"round {line['round']} node {name}: tickets_micro_usdc {tickets!r}")
        if sum(int(g) * c for g, c in tickets.items()) != node["fees"]:
            raise RecordError(f"round {line['round']} node {name}: its tickets sum to"
                              f" {sum(int(g) * c for g, c in tickets.items())}, its fees are {node['fees']}")
    for name, app in line["apps"].items():
        keys(f"round {line['round']} app {name}", app, APP)


def check_run(run: dict) -> None:
    # `candidate`, after `rulebook`: the candidate rule set the run was made under, by name; a record
    # without it, every record of the rulebook's, reads as null.
    at = RUN.index("rulebook") + 1
    keys("run.json", run, RUN[:at] + (("candidate",) if "candidate" in run else ()) + RUN[at:-1]
         + tuple(k for k in LATER if k in run) + ("outcome",))
    if not (run.get("candidate") is None or isinstance(run["candidate"], str) and run["candidate"]):
        raise RecordError(f"run.json candidate: {run['candidate']!r}, expected a name or null")
    if not isinstance(run.get("warnings", []), list):
        raise RecordError(f"run.json warnings: {run['warnings']!r}, expected a list")
    for warning in run.get("warnings", []):
        keys("run.json warning", warning, WARNING)
    for vote in run.get("voted") or []:
        keys("run.json voted", vote, VOTED)
    for f in run.get("faults") or []:
        check_fault(f)
    if run.get("buyback") is not None:
        keys("run.json buyback", run["buyback"], BUYBACK)
        for step in run["buyback"]["steps"]:
            keys("run.json buyback step", step, (BUYBACK_STEP if "round" not in step else
                 SCHEDULED_BUY if step["action"] == "buy" else SCHEDULED_STEP) + (("credited",) if "credited" in step else ()))
            if step["bought"] is not None:
                keys("run.json buyback bought", step["bought"], BOUGHT)
            if "credited" in step:
                check_credited(step, run.get("candidate"))
    keys("run.json explorer", run["explorer"], EXPLORER)
    for r, figs in run["explorer"]["rounds"].items():
        keys(f"run.json explorer round {r}", figs, EXPLORER_ROUND)
    for changed in run["changed_parameters"]:
        keys("run.json changed parameter", changed, ANNOUNCED if "announced_chain_round" in changed else CHANGED)
    keys("run.json outcome", run["outcome"], OUTCOME)


def check_credited(step: dict, candidate: str | None = None) -> None:
    """A buy's `credited`, the step's last key: on a buy that took effect
    (not refused, with a receipt), each amount a whole number of wei, and
    together what it bought less what it burned, which is above 0. Its
    `bonded_wei`, by node, is a candidate's only: refused in a record whose
    `candidate` is null."""
    where = f"run.json buyback {step['action']} of chain round {step['chain_round']}: credited"
    bonded = isinstance(step["credited"], dict) and BONDED in step["credited"]
    if bonded and candidate is None:
        raise RecordError(f"{where} holds {BONDED}, which only a run under a candidate bonds, and run.json names none")
    keys(where, step["credited"], CREDITED + ((BONDED,) if bonded else ()))
    if step["action"] != "buy" or step["refused"] is not None or step["bought"] is None:
        raise RecordError(f"{where} on a step that is not a buy that took effect")
    by_node = step["credited"].get(BONDED, {})
    if not isinstance(by_node, dict) or not all(isinstance(n, str) and n for n in by_node):
        raise RecordError(f"{where} {BONDED} {by_node!r}: wei by node")
    amounts = ([step["credited"][k] for k in CREDITED] + list(by_node.values())
               + [step["bought"].get(k) for k in ("lpt_out_wei", "burned_wei")])
    if not all(isinstance(v, str) and WEI.fullmatch(v) for v in amounts):
        raise RecordError(f"{where} {step['credited']!r} and bought {step['bought']!r}: each amount a whole number of wei")
    rest = int(step["bought"]["lpt_out_wei"]) - int(step["bought"]["burned_wei"])
    total = sum(int(step["credited"][k]) for k in CREDITED) + sum(int(v) for v in by_node.values())
    if rest <= 0 or total != rest:
        raise RecordError(f"{where} sums to {total}, what was bought and not burned is {rest}")


def check_fault(f: dict) -> None:
    """One of run.json's faults: its keys, and an orchestrator's cohort, each
    ticket's state agreeing with its blocks and rounds (cohort's rules) and
    `by_state` summed from its tickets."""
    if not isinstance(f, dict) or f.get("service") not in (scenario.NODE_SERVICE, scenario.KEEPER_SERVICE):
        raise RecordError(f"run.json fault: {f!r}")
    keys(f"run.json fault of {f.get('node') or f['service']}", f,
         ORCHESTRATOR_FAULT if f["service"] == scenario.NODE_SERVICE else KEEPER_FAULT)
    if f["service"] == scenario.KEEPER_SERVICE:
        if (f["length_blocks"] is None) != (f["late_blocks"] is None) or (
                f["length_blocks"] is not None and f["late_blocks"] != f["length_blocks"] - scenario.ROUND_BLOCKS):
            raise RecordError(f"run.json keeper fault: late_blocks is its length less {scenario.ROUND_BLOCKS}: {f!r}")
        return
    where = f"run.json fault of {f['node']}"
    for x in f["cohort"]:
        keys(f"{where}: a cohort ticket", x, COHORT_TICKET)
        if x["state"] not in STATES:
            raise RecordError(f"{where}: a cohort ticket's state {x['state']!r}")
        if x["sig"] in f["dropped"] or sum(1 for y in f["cohort"] if y["sig"] == x["sig"]) > 1:
            raise RecordError(f"{where}: ticket {x['sig']} is in the cohort twice, or dropped and in it")
        settled = x["settled_block"]
        if settled is not None and (f["stopped_block"] is None or settled <= f["stopped_block"]):
            raise RecordError(f"{where}: ticket {x['sig']} settled at block {settled}, at or before the stop:"
                              " it is not in the cohort")
        if settled is not None:
            want = "settled_down" if settled <= f["started_block"] else "settled_late"
        else:
            want = "lost" if x["created_chain_round"] + VALID_ROUNDS < f["started_chain_round"] else "unresolved"
        if x["state"] != want or (settled is None) != (x["settled_by"] is None):
            raise RecordError(f"{where}: ticket {x['sig']} is {x['state']}, its blocks and rounds make it {want}")
    if f["by_state"] != by_state(f["cohort"]):
        raise RecordError(f"{where}: by_state {f['by_state']} is not its cohort's {by_state(f['cohort'])}")
    if f["candidates"] != len(f["cohort"]) + len(f["dropped"]):
        raise RecordError(f"{where}: {f['candidates']} candidates, {len(f['cohort'])} in the cohort and"
                          f" {len(f['dropped'])} dropped")


def read_lines(path: Path) -> list[dict]:
    try:
        return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    except (OSError, ValueError) as error:
        raise RecordError(f"{path}: {error}") from None


def read(folder: Path) -> tuple[scenario.Scenario, dict, list[dict], list[dict]]:
    """A run folder: its scenario, run.json, acts and round lines, each checked against the format."""
    folder = Path(folder)
    s = scenario.read(folder / "scenario.toml")
    try:
        run = json.loads((folder / "run.json").read_text())
    except (OSError, ValueError) as error:
        raise RecordError(f"{folder / 'run.json'}: {error}") from None
    check_run(run)
    acts, rounds = read_lines(folder / "acts.jsonl"), read_lines(folder / "rounds.jsonl")
    for line in acts:
        check_act(line)
        if line["act"] in ADDRESS_ACTS and (line["block"] is None) != (run["way"] == "fast"):
            raise RecordError(f"a {line['act']} line of a {run['way']} run: {line!r}: a block with a chain, none without")
    for line in rounds:
        check_round(line)
    check_rollups(s, acts, rounds)
    found = holds_together(s, run, acts, rounds)
    if found:
        raise RecordError(found)
    return s, run, acts, rounds


CALCULATED = ("capped_wei", "kept", "eligible_wei")  # the calculator's: reconciliation compares them (CALCULATOR_DIFFERS)


def check_rollups(s: scenario.Scenario, acts: list[dict], rounds: list[dict], booked: int = 0, settled: int = 0,
                  held: dict[str, int] | None = None) -> None:
    """Each round line's own sums against what they are summed from: the
    totals, costs, bookings, unserved counts and carried are recomputed from
    the line's node fees and stakes, its settlements and the acts, and a line
    whose stored figure differs is refused. Carried is recomputed here, apart
    from the writer's own running sum. `booked` and `settled` are the totals
    of the rounds before the first line given, whose acts are not given, and
    `held` each node's cash at that round's end. A node's `cash` is its sale
    lines summed, and its `held` the last plus received, less cost, plus sales."""
    by_round = by_round_of(acts)
    counted = None  # the last round whose acts are counted in `booked`
    for line in rounds:
        r = line["round"]
        settled += sum(v for app in line["apps"].values() for v in app["settled"].values())
        upto = [rr for rr in by_round if rr <= r] if counted is None else range(counted + 1, r + 1)
        booked += sum(a["booked_micro_usdc"] for rr in upto for a in jobs_of(by_round.get(rr, [])))
        counted = r if counted is None else max(counted, r)
        nodes = line["orchestrators"]
        read = RoundRead(line["chain_round"], {n: o["fees"] for n, o in nodes.items()},
                         {o.name: int(nodes.get(o.name, {}).get("stake_wei", 0)) for o in s.orchestrators},
                         {a: dict(app["settled"]) for a, app in line["apps"].items()},
                         minted_wei={n: int(o.get("minted_wei", 0)) for n, o in nodes.items()},
                         tickets_micro_usdc={n: tickets_of(o) for n, o in nodes.items()}, market=line.get("market"),
                         offers={n: {c: (x["price_micro_usdc"], x["capacity"]) for c, x in o["offers"].items()}
                                 for n, o in nodes.items()} if all("offers" in o for o in nodes.values()) else None,
                         **validated_of(line),
                         cash={n: {"received": o["cash"]["received"], "lpt_wei": int(o["cash"]["lpt_wei"])}
                               for n, o in nodes.items() if isinstance(o.get("cash"), dict)})
        want = round_line(s, r, read, by_round.get(r, []), booked - settled, held)
        held = {n: o["cash"]["held"] for n, o in nodes.items() if isinstance(o.get("cash"), dict)}
        want["capped_wei"] = line["capped_wei"]
        for n, o in want["orchestrators"].items():
            for figure in CALCULATED[1:]:
                o[figure] = nodes.get(n, {}).get(figure)
        if line != want:
            raise RecordError(f"round {r}: " + "; ".join(differences(line, want)))


def validated_of(line: dict) -> dict:
    """A round line's scores, members and validator pay, as a RoundRead takes
    them, or nothing for a line without validators."""
    if "members" not in line:
        return {}
    pay = line["validator_pay"]
    return {"scores": {n: o["score"] for n, o in line["orchestrators"].items()}, "members": list(line["members"]),
            "validator_pay": {"validators_wei": int(pay["validators_wei"]), "treasury_wei": int(pay["treasury_wei"]),
                              "paid_wei": {m: int(v) for m, v in pay["paid_wei"].items()}}}


def tickets_of(node: dict) -> dict[int, int]:
    """A round line node's tickets, {gross: count}, as whole numbers."""
    return {int(g): c for g, c in node.get("tickets_micro_usdc", {}).items()}


def by_round_of(acts) -> dict[int, list[dict]] | ByRound:
    """Each round's acts, by round, in the record's order: of a list, a
    dict; of a record's Acts, its ByRound, which reads a round's acts when
    asked for them."""
    if isinstance(acts, Acts):
        return acts.by_round()
    out: dict[int, list[dict]] = {}
    for a in acts:
        out.setdefault(a["round"], []).append(a)
    return out


ROUND_FIRST = b'{"round":'  # how an act line the record writes begins


def literal(raw: bytes) -> bool:
    """Whether a line spells every string as its bytes: JSON writes any other
    spelling of a key or a value (an escape) with a backslash. Only such a
    line may be passed over for lacking a name, quoted; any other is read."""
    return b"\\" not in raw


def may_hold(raw: bytes, marks: list[bytes]) -> bool:
    """Whether a line may hold one of these quoted names: it holds one as
    written, or it is not literal and must be read to tell."""
    return not literal(raw) or any(m in raw for m in marks)


def round_of(raw: bytes) -> int:
    """An act line's round, from the line as written: its first key when the
    line is literal and names `round` once, else read."""
    if raw.startswith(ROUND_FIRST) and literal(raw) and raw.count(b'"round"') == 1:
        end = raw.find(b",", len(ROUND_FIRST))
        if end > 0 and raw[len(ROUND_FIRST):end].lstrip(b"-").isdigit():
            return int(raw[len(ROUND_FIRST):end])
    return json.loads(raw)["round"]


class Acts:
    """A record's acts.jsonl read back as it is gone through, so no act is
    held for longer than a caller holds it: each iteration reads the file
    again from its start, in its order. by_round() indexes where each
    round's lines are, once; of_kind() reads only the lines of some acts."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._by_round: ByRound | None = None

    def __iter__(self):
        with open(self.path, "rb") as f:
            for raw in f:
                if raw.strip():
                    yield json.loads(raw)

    def of_kind(self, *kinds: str):
        """The acts of these kinds, in the record's order; a line is read only
        when it may hold one of their names (may_hold), however it is spaced."""
        marks = [b'"' + k.encode() + b'"' for k in kinds]
        with open(self.path, "rb") as f:
            for raw in f:
                if may_hold(raw, marks):
                    a = json.loads(raw)
                    if a["act"] in kinds:
                        yield a

    def by_round(self) -> ByRound:
        if self._by_round is None:
            runs: dict[int, list[list[int]]] = {}  # round: [offset, lines], one for each stretch of its lines
            last: dict[int, int] = {}  # round: the offset just after its last line
            at = 0
            with open(self.path, "rb") as f:
                for raw in f:
                    if raw.strip():
                        r = round_of(raw)
                        if last.get(r) == at:
                            runs[r][-1][1] += 1
                        else:
                            runs.setdefault(r, []).append([at, 1])
                        last[r] = at + len(raw)
                    at += len(raw)
            self._by_round = ByRound(self.path, runs)
        return self._by_round


class ByRound:
    """A record's acts by round, as by_round_of gives a list's, each round's
    read from acts.jsonl when asked for: get(r) is a new list each time."""

    def __init__(self, path: Path, runs: dict[int, list[list[int]]]):
        self.path, self.runs = path, runs

    def __iter__(self):
        return iter(self.runs)

    def __contains__(self, r: int) -> bool:
        return r in self.runs

    def get(self, r: int, default=None) -> list[dict] | None:
        if r not in self.runs:
            return default
        out = []
        with open(self.path, "rb") as f:
            for at, lines in self.runs[r]:
                f.seek(at)
                out += [json.loads(f.readline()) for _ in range(lines)]
        return out

    def __getitem__(self, r: int) -> list[dict]:
        if r not in self.runs:
            raise KeyError(r)
        return self.get(r)


def of_kind(acts, *kinds: str) -> list[dict]:
    """The acts of these kinds, in the record's order, of a list or of a record's Acts."""
    return list(acts.of_kind(*kinds)) if isinstance(acts, Acts) else [a for a in acts if a["act"] in kinds]


def differences(got, want, at: str = "") -> list[str]:
    if isinstance(got, dict) and isinstance(want, dict):
        return [d for k in [*want, *(k for k in got if k not in want)]
                for d in differences(got.get(k), want.get(k), f"{at}.{k}" if at else k)]
    return [] if got == want else [f"{at} is {got!r}, its own lines give {want!r}"]


# --- the folder -------------------------------------------------------------------

def reserve(folder: Path) -> Path:
    """The folder, made now and empty, for one run alone. When another run
    already has the name (two runs of one file started in the same second),
    the first free of <name>-2, <name>-3, ...: each is made by one mkdir,
    which fails when it exists, so two runs never share a folder and
    neither record is lost."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        at = folder if n == 1 else folder.with_name(f"{folder.name}-{n}")
        try:
            at.mkdir()
            return at
        except FileExistsError:
            n += 1


class Record:
    """A run folder being written: the scenario as run, then each act and
    each round as it happens, and run.json, rewritten at each change. It
    holds the acts of the rounds from the last with a line on, which play
    still reads, and running sums of the rest: every act is in acts.jsonl,
    read back by `acts`."""

    def __init__(self, folder: Path, s: scenario.Scenario, text: str, run: dict):
        self.folder, self.s, self.run = reserve(Path(folder)), s, run
        (self.folder / "scenario.toml").write_text(text)
        # One handle for the run, a line written as each act happens: opening the
        # file again for each act took two thirds of the time a long run spent writing acts.
        self.acts_file = open(self.folder / "acts.jsonl", "w", buffering=1)
        (self.folder / "rounds.jsonl").write_text("")
        self.rounds: list[dict] = []
        self.by_round: dict[int, list[dict]] = {}  # the acts of the rounds from the last with a line on
        self.booked = self.settled = 0  # to the last round line written
        self.owed: dict[tuple[str, str], int] = {}  # booked less settled to date, by app and node (balance)
        # Each node's jobs of each round, by capability: those served and what all booked (play.own_round).
        self.served: dict[tuple[int, str], tuple[dict[str, int], dict[str, int]]] = {}
        # Each app's own record of where it last paid, by capability: the node of
        # its latest job of the capability that booked a payment.
        self.last_paid: dict[str, dict[str, str]] = {}
        self.write_run()

    def close(self) -> None:
        """The record's handle on acts.jsonl closed: no act is written after."""
        self.acts_file.close()

    def write_run(self) -> None:
        check_run(self.run)
        (self.folder / "run.json").write_text(json.dumps(self.run, indent=1) + "\n")

    @property
    def acts(self) -> Acts:
        """Every act written so far, read back from acts.jsonl as it is gone through."""
        return Acts(self.folder / "acts.jsonl")

    def act(self, line: dict) -> None:
        check_act(line)
        self.by_round.setdefault(line["round"], []).append(line)
        if line["act"] == "job":
            if line["booked_micro_usdc"]:
                self.last_paid.setdefault(line["who"], {})[line["capability"]] = line["to"]
                if line["to"] is not None:
                    key = (line["who"], line["to"])
                    self.owed[key] = self.owed.get(key, 0) + line["booked_micro_usdc"]
            if line["to"] is not None:
                served, booked = self.served.setdefault((line["round"], line["to"]), ({}, {}))
                booked[line["capability"]] = booked.get(line["capability"], 0) + line["booked_micro_usdc"]
                if line["outcome"] == "succeeded":
                    served[line["capability"]] = served.get(line["capability"], 0) + 1
        self.acts_file.write(json.dumps(line, separators=(",", ":")) + "\n")

    def jobs(self, round_: int) -> int:
        return len(jobs_of(self.by_round.get(round_, [])))

    def round(self, round_: int, read: RoundRead) -> dict:
        """The round's line, written once its own sums are checked; each round
        costs the same however many came before."""
        last = self.rounds[-1]["round"] if self.rounds else 0
        mine = [a for r in range(last + 1, round_ + 1) for a in self.by_round.get(r, ())]
        booked = self.booked + sum(a["booked_micro_usdc"] for a in jobs_of(mine))
        settled = self.settled + sum(sum(v.values()) for v in read.settled_micro_usdc.values())
        held = {n: o["cash"]["held"] for n, o in self.rounds[-1]["orchestrators"].items() if "cash" in o} if self.rounds else None
        line = round_line(self.s, round_, read, self.by_round.get(round_, []), booked - settled, held)
        check_round(line)
        check_rollups(self.s, mine, [line], self.booked, self.settled, held)
        self.booked, self.settled = booked, settled
        for app, entry in line["apps"].items():
            for node, v in entry["settled"].items():
                self.owed[(app, node)] = self.owed.get((app, node), 0) - v
        for r in [r for r in self.by_round if r < round_]:  # play reads no round before this one again
            del self.by_round[r]
        self.rounds.append(line)
        if read.explorer is not None:
            self.run["explorer"]["rounds"][str(read.chain_round)] = read.explorer
        with open(self.folder / "rounds.jsonl", "a") as f:
            f.write(json.dumps(line, separators=(",", ":")) + "\n")
        self.write_run()
        return line

    def explorer(self, chain_round: int, figures: dict) -> None:
        """What the explorer showed for an ended chain round, read after its line was written."""
        self.run["explorer"]["rounds"][str(chain_round)] = figures
        self.write_run()

    def unsettled(self) -> dict[tuple[str, str], int]:
        """Each app and node whose booked to date differs from its settled to date."""
        return {k: v for k, v in self.owed.items() if v}


def balance(acts: list[dict], rounds: list[dict]) -> dict[tuple[str, str], int]:
    """Booked less settled to date, by app and node."""
    out: dict[tuple[str, str], int] = {}
    for a in acts:
        if a["act"] == "job" and a["to"] is not None and a["booked_micro_usdc"]:
            out[(a["who"], a["to"])] = out.get((a["who"], a["to"]), 0) + a["booked_micro_usdc"]
    for line in rounds:
        for app, entry in line["apps"].items():
            for node, v in entry["settled"].items():
                out[(app, node)] = out.get((app, node), 0) - v
    return out


# --- reconciliation ---------------------------------------------------------------

def minted(line: dict, acts: list[dict], by_chain_round: dict[int, dict],
           in_force=None, *, rules: str | None) -> tuple[str, str] | None:
    """A round's claims against the calculator: each claim that succeeded
    minted the calculator's pay for its earning round's fees and stake at the
    score it was paid at (its earning round's eligible_wei at 10^6, a claim
    with no score being one of a record from before scores), and each node's
    minted_wei, read from the chain, is what its claims of the round minted.
    `in_force(file round)` gives the values in force in a file round (the
    rulebook's when not given), under the rule set `rules`. The first difference, as (code,
    detail), or None."""
    want: dict[str, int] = {}
    for a in acts:
        if a["act"] != "claim" or a["outcome"] != "succeeded":
            continue
        earned = by_chain_round.get(a["earned_round"])
        if earned is None:
            return INCOMPLETE, f"{a['who']} claimed chain round {a['earned_round']}, which the record has no line for"
        eligible = earned["orchestrators"][a["node"]]["eligible_wei"]
        score = a.get("score", figures.SCORE)
        if score != figures.SCORE:
            nodes = earned["orchestrators"]
            eligible = str(figures.paid_at(earned["chain_round"], {n: o["fees"] for n, o in nodes.items()},
                                           {n: int(o["stake_wei"]) for n, o in nodes.items()}, a["node"], score,
                                           in_force(earned["round"]) if in_force else None, rules=rules))
        if a["minted_wei"] != eligible:
            return CALCULATOR_DIFFERS, (f"{a['node']}'s claim of chain round {a['earned_round']} at score {score:,}"
                                        f" minted {a['minted_wei']}, the calculator's {eligible}")
        want[a["node"]] = want.get(a["node"], 0) + int(a["minted_wei"])
    for n, o in line["orchestrators"].items():
        if int(o["minted_wei"]) != want.get(n, 0):
            return CALCULATOR_DIFFERS, (f"the chain minted {o['minted_wei']} for {n}'s claims in chain round"
                                        f" {line['chain_round']}, its claims {want.get(n, 0)}")
    return None


def validator_steps(acts: list[dict], rounds: list[dict]) -> tuple[list[tuple[int, dict[str, int]]], list[dict], dict]:
    """The calculator's validators case for a record: each line's stakes at
    its chain round's start; each opt-in and vote of acts.jsonl as a step in
    its chain round, in the record's order, and after the round's acts an
    observe step of every node. Also each step's label, by what it is: the
    act's index in `acts`, or ("observe", round, node)."""
    stakes = [(line["chain_round"], {n: int(o["stake_wei"]) for n, o in line["orchestrators"].items()}) for line in rounds]
    by: dict[int, list[dict]] = {}  # the validator acts alone, each with its index in `acts`
    for i, a in enumerate(acts):
        if a["act"] in VALIDATOR_ACTS:
            by.setdefault(a["round"], []).append(dict(a, index=i))
    steps, labels = [], {}
    for line in rounds:
        r, chain = line["round"], line["chain_round"]
        for a in by.get(r, []):
            if a["act"] in VALIDATOR_ACTS:
                step = {"step": str(len(steps) + 1), "round": str(chain), "action": a["act"].replace("-", "_"),
                        "node": a["node"]}
                if a["act"] == "vote":
                    step.update(target=a["target"], score=str(a["score"]))
                steps.append(step)
                labels[step["step"]] = a["index"]
        for n in line["orchestrators"]:
            steps.append({"step": str(len(steps) + 1), "round": str(chain), "action": "observe", "target": n})
            labels[steps[-1]["step"]] = ("observe", r, n)
    return stakes, steps, labels


def scored(s: scenario.Scenario, acts: list[dict], rounds: list[dict], run: dict | None = None) -> dict[int, str]:
    """A record's votes against the calculator's validators case (R-11,
    R-13) for its opt-ins and votes and its lines' stakes: each act refused
    or not as the calculator says, with its code; each line's members and
    each node's score at its round's end; each claim's score, the line's of
    its round, since a round's votes come before its claims; and each line's
    validator pay, the calculator's for its members and their stakes (R-10,
    R-14). What differs, by the file's round; empty for a record without
    validators. Live (`run["voted"]` a list), each chain round's votes that
    succeeded are the chain's own: the votes Scores took that round (its
    Voted events), no more and no fewer."""
    if not rounds or "members" not in rounds[0]:
        return {}
    stakes, steps, labels = validator_steps(acts, rounds)
    got = figures.scores(stakes, steps, s.deployment, rules=s.candidate)
    refused = {labels[x["step"]]: x["code"] for x in got["refused"]}
    seen = {labels[x["step"]][1:]: x for x in got["observed"]}
    out: dict[int, str] = {}

    def differs(r: int, text: str) -> None:
        out.setdefault(r, text)
    for i, a in enumerate(acts):
        if a["act"] in VALIDATOR_ACTS and a["round"] in {line["round"] for line in rounds}:
            want = refused.get(i)
            if (a["outcome"] == "refused") != (want is not None) or a.get("code") != want:
                differs(a["round"], f"{a['who']}'s {a['act']} {a.get('target', '')} is {a['outcome']} {a.get('code') or ''},"
                                    f" the calculator's {'refused ' + want if want else 'succeeded'}")
    lines = {line["round"]: line for line in rounds}
    for line in rounds:
        r = line["round"]
        members = sorted(seen[(r, next(iter(line["orchestrators"])))]["members"], key=str.encode)
        if line["members"] != members:
            differs(r, f"the members of chain round {line['chain_round']} are {line['members']}, the calculator's {members}")
        for n, o in line["orchestrators"].items():
            if o["score"] != seen[(r, n)]["score"]:
                differs(r, f"{n}'s score at the end of chain round {line['chain_round']} is {o['score']:,},"
                           f" the calculator's {seen[(r, n)]['score']:,}")
        pay = figures.validator_pay(line["chain_round"], {m: int(line["orchestrators"][m]["stake_wei"]) for m in members},
                                    s.in_force(r), rules=s.candidate)
        want = {"validators_wei": str(pay["validators_wei"]), "treasury_wei": str(pay["treasury_wei"]),
                "paid_wei": {m: str(v) for m, v in pay["paid_wei"].items()}}
        if line["validator_pay"] != want:
            differs(r, f"chain round {line['chain_round']}'s validator pay is {line['validator_pay']}, the calculator's {want}")
    if run is not None and run.get("voted") is not None:
        file_round = {line["chain_round"]: line["round"] for line in rounds}
        recorded: dict[tuple, int] = {}
        for a in acts:
            if a["act"] == "vote" and a["outcome"] == "succeeded" and a["round"] in lines:
                key = (lines[a["round"]]["chain_round"], a["node"], a["target"], a["score"])
                recorded[key] = recorded.get(key, 0) + 1
        chain: dict[tuple, int] = {}
        for v in run["voted"]:
            key = (v["chain_round"], v["node"], v["target"], v["score"])
            chain[key] = chain.get(key, 0) + 1
        for key in sorted(set(recorded) | set(chain), key=lambda k: (k[0], k[1].encode(), k[2].encode(), k[3])):
            if recorded.get(key, 0) != chain.get(key, 0):
                differs(file_round.get(key[0], rounds[-1]["round"]),
                        f"{key[1]}'s vote of {key[3]:,} on {key[2]} in chain round {key[0]}: {chain.get(key, 0)} on the"
                        f" chain, {recorded.get(key, 0)} in the record")
    for a in acts:
        if a["act"] == "claim" and a["outcome"] == "succeeded" and a["round"] in lines:
            want = lines[a["round"]]["orchestrators"][a["node"]]["score"]
            if a.get("score") != want:
                differs(a["round"], f"{a['node']}'s claim of chain round {a['earned_round']} read score {a.get('score')},"
                                    f" the round's {want}")
    return out


def outcome(code: str, round_: int | None = None, detail: str = "") -> dict:
    return {"code": code, "round": round_, "detail": detail}


CLAIM_WINDOW = 21  # rounds after the reward delay (R-12)


def holds_together(s: scenario.Scenario, run: dict, acts: list[dict], rounds: list[dict]) -> str | None:
    """What makes a record impossible, or None: a claim that succeeded in a
    chain round outside its earning round's claim window (R-12: the earning
    round plus the reward delay in force, to 21 rounds after), and a value
    the file's [deployment] changes that run.json does not list in
    changed_parameters and stand_ins; a record with offers in some round,
    or with offer acts, missing them for a node in another round; and
    offers in force that are not the file's with its offer acts applied.
    It reads only the acts held_acts keeps, read once."""
    acts, last = held_acts(s, acts)
    default_delay = scenario.rulebook_parameters()["reward_delay_rounds"] if any(a["act"] == "claim" for a in acts) else 0
    executed = {line["round"]: line["chain_round"] for line in rounds}
    for a in acts:
        if a["act"] != "claim" or a["outcome"] != "succeeded" or a["round"] not in executed:
            continue
        at, earned = executed[a["round"]], a["earned_round"]
        # the reward delay in force for the earning round (R-25)
        changed = s.in_force(earned - (run["first_chain_round"] or 1) + 1)
        delay = changed.get("reward_delay_rounds") or default_delay
        if not earned + delay <= at <= earned + delay + CLAIM_WINDOW:
            return (f"{a['who']}'s claim of chain round {earned} succeeded in chain round {at}, outside its claim"
                    f" window, rounds {earned + delay} to {earned + delay + CLAIM_WINDOW}")
    held = [all("offers" in o for o in line["orchestrators"].values()) for line in rounds]
    if not all(held) and (any("offers" in o for line in rounds for o in line["orchestrators"].values())
                          or any(a["act"] in ("offer", "withdraw-offer") for a in acts)):
        return (f"round {rounds[held.index(False)]['round']} has a node without offers and switches; a record holds them"
                " for every node of every round, or, from before them, for none and with no offers or withdrawals")
    offered = [a for a in acts if a["act"] in ("offer", "withdraw-offer")]
    for line in rounds if all(held) else ():
        want = offers_in_force(s, offered, line["round"])
        got = {n: o["offers"] for n, o in line["orchestrators"].items() if o["offers"] or n in want}
        if got != want:
            return (f"round {line['round']}: the offers in force are {got}, the file's with the offers and withdrawals"
                    f" that succeeded {want}")
    short = {o.name for o in s.orchestrators if o.strategy == scenario.SHORT}
    sale = "swap" if s.on_schedule else SELL  # to the pool, else at the file's stated price
    sold = {id(a) for a in sales_of(acts, {o.name for o in s.orchestrators})}
    for a in acts:
        if ("reason" in a or id(a) in sold) and a["who"] not in short:
            return f"{a['who']}'s {a['act']} of round {a['round']} has a reason or is a sale: only a {scenario.SHORT} operator's acts do"
        if id(a) in sold and (a["act"] != sale or "usdc_micro_usdc" in a):
            return (f"{a['who']}'s sale of round {a['round']} is a {a['act']} of {a.get('lpt_wei', 0)} wei of LPT: a file"
                    f" {'that buys' if s.on_schedule else 'that does not buy'} on schedule sells LPT by {sale}")
        if a["act"] == SELL and a["price_micro_usdc"] != s.lpt_price_micro_usdc:
            return f"{a['who']}'s sale of round {a['round']} is at {a['price_micro_usdc']}, the file's price {s.lpt_price_micro_usdc}"
        if a["who"] in short and a["act"] in REASON_OF and a.get("reason") != REASON_OF[a["act"]]:
            return (f"{a['who']}'s {a['act']} of round {a['round']} has reason {a.get('reason')!r}: a {scenario.SHORT}"
                    f" operator takes it for {REASON_OF[a['act']]!r}")
    for name in short:  # each sale is every whole LPT on hand at its round's start, once, in a file round the record holds
        sales = sales_of(acts, {name})
        held = 0
        for line in rounds:
            now = [a for a in sales if a["round"] == line["round"]]
            whole = held // scenario.LPT_WEI * scenario.LPT_WEI
            if len(now) > 1 or (now and int(now[0]["lpt_wei"]) != whole):
                return (f"{name}'s sales of round {line['round']} are {[a['lpt_wei'] for a in now]} wei: it sells every"
                        f" whole LPT it held at the round's start, {whole} wei, once")
            held = int(line["orchestrators"][name]["cash"]["lpt_wei"])
        if any(a["round"] not in {line["round"] for line in rounds} or a["round"] > s.rounds for a in sales):
            return f"{name} has a sale in a round the record holds no line for, or past the file's {s.rounds}: a drain round sells nothing"
        # A sale to the pool is made at its round's market step. A record with no buys yet is not placed
        # here: a file that buys and whose record holds no buy is INCOMPLETE on its own (reconcile). A buy
        # after the drain has no file round and no sales to place.
        steps = {x["round"]: x for x in (run.get("buyback") or {}).get("steps", ())
                 if x["action"] == "buy"} if s.on_schedule else {}
        chain = {line["round"]: line["chain_round"] for line in rounds}
        for a in sales if s.on_schedule and steps else ():
            buy = steps.get(a["round"])
            if buy is None or (a["chain_round"], a["time"]) != (chain[a["round"]], buy["time"]):
                return (f"{name}'s sale of round {a['round']} is at chain round {a['chain_round']}, time {a['time']}: its"
                        f" round's market step is at chain round {chain[a['round']]}, time {buy and buy['time']}")
    validating = any(o.validator for o in s.orchestrators)
    for line in rounds:
        if ("members" in line) != validating:
            return (f"round {line['round']}'s line {'lacks' if validating else 'holds'} the scores, members and validator"
                    f" pay a file {'with' if validating else 'without'} validators records")
    timed = [c for c in run["changed_parameters"] if "announced_chain_round" in c]
    if timed != calendar_parameters(s, run["first_chain_round"] or 0):
        return f"run.json's announced changes {timed} are not the file's [[announcements]] from its round 1"
    listed = [c for c in run["changed_parameters"] if "announced_chain_round" not in c]
    counts_from = {c["counts_from_chain_round"] for c in listed}
    want = changed_parameters(s, min(counts_from)) if len(counts_from) == 1 else changed_parameters(s, 0)
    if listed != want or (want and want[0]["counts_from_chain_round"] > (run["first_chain_round"] or 0)):
        return f"run.json's changed_parameters {listed} are not the file's [deployment], {s.deployment}, in force by its round 1"
    missing = [x for x in stand_ins(s) if x not in run["stand_ins"]
               and not (x == OBSERVED_STAND_IN and OBSERVED_STAND_IN_BEFORE in run["stand_ins"])]
    if missing:
        return f"run.json's stand_ins do not list {'; '.join(missing)}"
    return faults_hold(s, run, acts, last)


HELD_KINDS = ("claim", "offer", "withdraw-offer", SELL, "swap", *FAULT_ACTS)  # the acts holds_together reads, by kind


def held_acts(s: scenario.Scenario, acts) -> tuple[list[dict], int]:
    """The acts holds_together and faults_hold read, in the record's order:
    those of HELD_KINDS, those with a reason, a short operator's, and jobs
    sent to a node in a round it is down; and the last round any act is of.
    Of a record's Acts, a line is read only when it may be one of them."""
    short = {o.name for o in s.orchestrators if o.strategy == scenario.SHORT}

    def kept(a: dict) -> bool:
        return (a["act"] in HELD_KINDS or "reason" in a or a["who"] in short
                or (a["act"] == "job" and a["to"] is not None and s.down(a["to"], a["round"])))
    if not isinstance(acts, Acts):
        return [a for a in acts if kept(a)], max((a["round"] for a in acts), default=0)
    last = max(acts.by_round(), default=0)
    if short or s.faults:
        return [a for a in acts if kept(a)], last
    marks = [b'"' + k.encode() + b'"' for k in (*HELD_KINDS, "reason")]
    out = []
    with open(acts.path, "rb") as f:
        for raw in f:
            if may_hold(raw, marks):
                a = json.loads(raw)
                if kept(a):
                    out.append(a)
    return out, last


def faults_hold(s: scenario.Scenario, run: dict, acts: list[dict], last: int | None = None) -> str | None:
    """A record of [[faults]] holds together when its fault lines are the
    file's, round by round; run.json lists each fault of the file, in its
    order, with its rounds; no job is sent to a node in its down rounds; and
    no ticket is in two cohorts."""
    for a in acts:
        if a["act"] == "job" and a["to"] is not None and s.down(a["to"], a["round"]):
            return f"{a['who']}'s job of round {a['round']} is sent to {a['to']}, which is down in that round"
    lines = [a for a in acts if a["act"] in FAULT_ACTS and "service" in a]
    want = [fault_line(r, f, act) for r in range(1, s.rounds + 1) for f, act in fault_lines(s, r)]
    last = max((a["round"] for a in acts), default=0) if last is None else last  # the last round of every act
    if lines != want[:len(lines)] or any(x["round"] < last for x in want[len(lines):]):
        return f"the record's fault lines {lines} are not the file's [[faults]], {want}"
    if not s.faults:
        return None if "faults" not in run or run["faults"] in (None, []) else "run.json lists faults the file does not have"
    listed = run.get("faults")
    if listed is None:
        return None  # a run stopped before it recorded them
    shape = [(f["service"], f.get("node"), f["from_round"], f.get("back_round")) for f in listed]
    if shape != [(f.service, f.node, f.from_round, f.back_round) for f in s.faults]:
        return f"run.json's faults {shape} are not the file's [[faults]]"
    sigs = [x["sig"] for f in listed for x in f.get("cohort") or []]
    if len(sigs) != len(set(sigs)):
        return "a ticket is in two faults' cohorts"
    return None


# --- the calculator's ledger, replaying the record's acts ----------------------------

def credited_buys(run: dict) -> list[dict]:
    """run.json's buys that took effect and did not burn all they bought: the
    ones that hand LPT to the treasury and to Claims (R-28)."""
    return [x for x in (run.get("buyback") or {}).get("steps", []) if x["action"] == "buy" and x["refused"] is None
            and x["bought"] and int(x["bought"]["lpt_out_wei"]) > int(x["bought"]["burned_wei"])]


FACES = "faces"  # a redeem step's count of identical tickets, when more than one


class NoStep(Exception):
    """An act the calculator's ledger has no step for: the reason a replay cannot be made."""


def ledger_steps(s: scenario.Scenario, acts: list[dict], rounds: list[dict], buys: list[dict] | tuple = ()
                 ) -> tuple[list[dict], str | None]:
    """ledger_steps_of's steps, as a list, or the reason it cannot be."""
    try:
        return [step for step, _ in ledger_steps_of(s, acts, rounds, buys)], None
    except NoStep as why:
        return [], str(why)


def ledger_steps_of(s: scenario.Scenario, acts, rounds: list[dict], buys: list[dict] | tuple = ()):
    """The record as the calculator's ledger steps: the nodes there from the
    start and the starting bonds the round before the file's first, one payer
    funded with every fee; then in each round, a node entering registers and
    is granted its own stake, the round's tickets are redeems (a node's
    identical tickets of the round one step, with their count), each act that
    succeeded is its step in the chain round of its file round (a later
    node's own bond among them, and the authority's announcements, R-25),
    each of `buys` (credited_buys) in its chain round is a `buy` of what it
    spent and bought, so the claims and withdrawals after it pay what R-28
    gives, and each node's stake is observed. A buy after the last line
    comes last. Each step is given with the act it is of (None for the
    others), as it is made, so no round's acts are held past it; an act it
    has no step for raises NoStep."""
    at = rounds[0]["chain_round"] - 1
    steps: list[tuple[dict, dict | None]] = []  # made, not yet given

    def add(act: dict | None = None, **step) -> None:
        steps.append(({k: (str(v) if isinstance(v, int) else v) for k, v in step.items()}, act))
    first = [o for o in s.orchestrators if o.enter_round <= 1]
    for o in first:
        add(round=at, action="register", node=o.name)
    for holder, node, lpt in ([(o.name, o.name, o.self_stake_lpt) for o in first]
                              + [(d.name, d.start_on, d.lpt) for d in s.delegators]):
        if lpt:
            add(round=at, action="grant_lpt", to=holder, amount_wei=lpt * scenario.LPT_WEI)
            add(round=at, action="bond", holder=holder, node=node, amount_wei=lpt * scenario.LPT_WEI)
    add(round=at, action="fund", payer="apps", deposit_micro_usdc=sum(line["fees_micro_usdc"] for line in rounds),
        earmark_micro_usdc=0)
    yield from steps
    by_round = by_round_of(acts)
    ticket = 0
    for line in rounds:
        steps = []
        r = line["chain_round"]
        mine = by_round.get(line["round"], [])
        for a in mine:
            if a["act"] == "register" and a["outcome"] == "succeeded":  # it enters before the round's jobs
                own = next(o for o in s.orchestrators if o.name == a["who"])
                add(round=r, action="register", node=own.name)
                add(round=r, action="grant_lpt", to=own.name, amount_wei=own.self_stake_lpt * scenario.LPT_WEI)
        for n, o in line["orchestrators"].items():
            for gross, count in o["tickets_micro_usdc"].items():
                if count:
                    add(round=r, action="redeem", ticket=f"t{ticket + 1}", payer="apps", node=n, created_round=r,
                        face_micro_usdc=int(gross), **({FACES: count} if count > 1 else {}))
                    ticket += count
        for a in mine:
            if a["act"] in ("job", "register", *NO_LEDGER_STEP) or a["outcome"] != "succeeded":
                continue
            if a["act"] == "announce":
                add(round=r, action="announce", caller=a["who"], group=scenario.GROUP_NUMBERS[a["group"]],
                    values=[str(v) for v in a["values"]])
                continue
            action = LEDGER_ACTS.get(a["act"])
            if action is None:
                raise NoStep(f"the calculator's ledger has no step here for {a['act']}")
            step = {"round": r, "action": action}
            if a["act"] == "claim":
                step.update(caller=a["who"], node=a["node"], earned_round=a["earned_round"],
                            score=a.get("score", figures.SCORE))
            elif a["act"] in ("set-cut", "set-fee-share"):
                key = "cut_millionths" if a["act"] == "set-cut" else "kept_millionths"
                step.update(caller=a["who"], node=a["node"], **{key: a[key]})
            else:
                step["holder"] = a["who"]
                for key in ("node", "from", "to", "amount_wei"):
                    if key in a:
                        step[key] = a[key]
                if "earned_rounds" in a:
                    step["rounds"] = [str(x) for x in a["earned_rounds"]]
            add(a, **step)
        for x in buys:
            if x["chain_round"] == r:
                add(round=r, action="buy", usdc_micro_usdc=x["bought"]["usdc_in_micro_usdc"], lpt_wei=x["bought"]["lpt_out_wei"])
        for o in s.orchestrators:
            add(round=r, action="observe_stake", node=o.name)
        yield from steps
    steps = []
    for x in buys:
        if x["chain_round"] > rounds[-1]["chain_round"]:
            add(round=x["chain_round"], action="buy", usdc_micro_usdc=x["bought"]["usdc_in_micro_usdc"],
                lpt_wei=x["bought"]["lpt_out_wei"])
    yield from steps


def ledger_inputs_of(acts, rounds: list[dict], buys: list[dict] | tuple = ()) -> dict:
    """ledger_inputs of the steps ledger_steps_of makes, from the record
    itself: an announcement that succeeded in a round with a line, and a buy
    in a line's chain round or after the last."""
    lined, chains = {line["round"] for line in rounds}, {line["chain_round"] for line in rounds}
    announces = any(a["outcome"] == "succeeded" and a["round"] in lined for a in of_kind(acts, "announce"))
    buying = any(x["chain_round"] in chains or x["chain_round"] > rounds[-1]["chain_round"] for x in buys)
    return {**({"authority": "G"} if announces else {}), **({"lpt_supply_wei": "0"} if buying else {})}


def ledger_inputs(steps: list[dict]) -> dict:
    """The ledger's inputs beside its steps: the authority when they announce,
    and a supply, which is not compared, when they buy."""
    return {**({"authority": "G"} if any(x["action"] == "announce" for x in steps) else {}),
            **({"lpt_supply_wei": "0"} if any(x["action"] == "buy" for x in steps) else {})}


def apply_step(replay, step: dict) -> list[dict | None]:
    """One of ledger_steps' steps applied to the calculator's ledger: what
    the ledger answered to each step it stands for. A redeem of `faces`
    identical tickets (t<n> onwards) is that many redeem steps: the payer's
    funds cover them all, so they settle together (the ledger's
    apply_funded_faces); else each is its own step."""
    count = int(step.get(FACES, 1))
    if step["action"] != "redeem" or count == 1:
        return [replay.apply(step)]
    face = {k: v for k, v in step.items() if k != FACES}
    first = int(face["ticket"][1:])
    tickets = [f"t{first + i}" for i in range(count)]
    try:
        replay.apply_funded_faces(face, tickets)
        return [None] * count
    except ValueError:  # not funded in full, or not a valid face: the ordinary steps, which change nothing first
        return [replay.apply(dict(face, ticket=x)) for x in tickets]


def ledger(s: scenario.Scenario, steps: list[dict], members: dict | None = None) -> dict:
    """The calculator's ledger for these steps (ledger_steps'): its result."""
    steps = [dict(x, step=str(i)) for i, x in enumerate(steps, 1)]
    replay = figures.ledger({"steps": steps, **ledger_inputs(steps), **({"members": members} if members else {})},
                            s.deployment, rules=s.candidate)
    for x in steps:
        apply_step(replay, x)
    return replay.result()


def ledger_replay(s: scenario.Scenario, acts: list[dict], rounds: list[dict], buys: list[dict] | tuple = (),
                  part_totals: dict | None = None, compared: list | None = None
                  ) -> tuple[str | None, tuple[int, str] | None]:
    """The record's acts replayed through the calculator's ledger, checked
    against what the record read from the chain: each node's stake in every
    round, and the parts each succeeded withdrawal paid its holder
    (received_wei) against the holder's parts the ledger held for those
    rounds just before it. The steps; the reason the replay cannot be made,
    which says nothing of the record's figures (an act the ledger has no
    step for or refuses); and the first difference, (file round, what
    differs), found before the ledger's first refusal: what comes after it
    is not compared. A buy of `buys` is a step of it (ledger_steps). A node
    with `cash`: in every round, `received` is what the replay paid its
    payout in that round, and `lpt_wei` its account's LPT less all its sale
    lines to then. Under a candidate, each buy's `credited`, its bonds by
    node included, is what the replay's `buy` step credited
    (figures.credited_by); `compared`, when given, takes each buy whose
    `credited` was compared, so a replay that stopped before a buy can be
    told from one that checked them all. Once nothing is refused and nothing
    differs, `part_totals`, when given, takes each holder's node parts stored
    in the replay, the withdrawn ones among them, in wei. The reason and the
    difference are returned; the steps are made as the replay takes them
    (ledger_steps_of), so no round's acts are held past its steps."""
    by_chain = {line["chain_round"]: line for line in rounds}
    bought = iter(buys)  # ledger_steps makes their `buy` steps in their order
    replay = figures.ledger(ledger_inputs_of(acts, rounds, buys), s.deployment, rules=s.candidate)
    refused, differs = [], None
    cash = {o.name for o in s.orchestrators if o.cash_micro_usdc is not None}
    paid = dict.fromkeys(cash, 0)  # each payout's USDC to the round before
    # The replay's result at a chain round's end, read once for all its cash nodes: their stakes are
    # observed one after another at the round's end, with no other step between.
    ended: tuple[str, dict] | None = None
    cash_sales = sales_of(of_kind(acts, SELL, "swap"), cash) if cash else []  # read once, for cash_differs
    try:
        for i, (x, a) in enumerate(ledger_steps_of(s, acts, rounds, buys), 1):
            if x["action"] == "withdraw_parts":  # `a`, its act
                parts = [replay.part(x["holder"], x["node"], e) for e in x["rounds"]]
                pays = sum(int(p["amount_wei"]) for p in parts if p and not p["withdrawn"])
            if x["action"] == "buy" and s.candidate is not None:
                buy = next(bought)
                answers, calc = figures.credited_by(replay, int(x["round"]), lambda: apply_step(replay, dict(x, step=str(i))),
                                                    rules=s.candidate)
            else:
                answers = apply_step(replay, dict(x, step=str(i)))
            got, codes = answers[-1], [a["code"] for a in answers if a and "code" in a]
            if codes:
                refused += [(x, code) for code in codes]
            elif differs or refused:  # after the ledger's first refusal, nothing is compared
                continue
            elif x["action"] == "observe_stake":
                line = by_chain[int(x["round"])]
                want = line["orchestrators"][x["node"]]["stake_wei"]
                if str(got["stake_wei"]) != want:
                    differs = (line["round"], f"the calculator's replay gives {x['node']} {got['stake_wei']} wei of stake"
                                              f" in chain round {x['round']}, the record {want}")
                elif x["node"] in cash:
                    if ended is None or ended[0] != x["round"]:
                        ended = (x["round"], replay.result())
                    differs = cash_differs(ended[1], line, x["node"], paid, cash_sales)
            elif x["action"] == "withdraw_parts" and pays != int(a["received_wei"]):
                differs = (a["round"], f"the calculator's replay pays {a['who']} {pays} wei of parts from {a['node']},"
                                       f" earned in chain rounds {', '.join(x['rounds'])}, withdrawn in round {a['round']}; the chain paid"
                                       f" {a['received_wei']}")
            elif x["action"] == "buy" and s.candidate is not None:
                if compared is not None:
                    compared.append(buy)
                if buy.get("credited") != calc:
                    line = by_chain.get(buy["chain_round"], rounds[-1])
                    differs = (line["round"], f"the buy in chain round {buy['chain_round']} credited {buy.get('credited')},"
                                              f" the calculator's replay of the record {calc}")
    except NoStep as why:  # no replay can be made: nothing it compared counts
        if compared is not None:
            compared.clear()
        return str(why), None
    except ValueError as error:
        return None if differs else f"the calculator refused the replay of the record's acts: {error}", differs
    if differs:
        return None, differs
    if refused:
        return (f"the calculator refuses {len(refused)} of the record's acts, the first"
                f" {refused[0][0]['action']} with {refused[0][1]}"), None
    if part_totals is not None:
        part_totals.update(replay.node_part_totals())
    return None, differs


def cash_differs(out: dict, line: dict, node: str, paid: dict[str, int], acts: list[dict]) -> tuple[int, str] | None:
    """A node's `cash` in a round line against the replay's result at that
    round's end, `out`: what the replay paid its payout since the round
    before (`paid`, updated), and its account's LPT less every sale to then
    (of `acts`, which may be its sales alone)."""
    got = int(out["paid_micro_usdc"].get(node, 0))
    received, paid[node] = got - paid[node], got
    sold = sum(int(a["lpt_wei"]) for a in sales_of(acts, {node}) if a["round"] <= line["round"])
    lpt = int(out.get("lpt_wei", {}).get(node, 0)) - sold
    cash = line["orchestrators"][node]["cash"]
    if cash["received"] != received:
        return line["round"], (f"the calculator's replay pays {node}'s payout {received:,} micro-USDC in chain round"
                               f" {line['chain_round']}, its cash received {cash['received']:,}")
    if int(cash["lpt_wei"]) != lpt:
        return line["round"], (f"the calculator's replay leaves {node} {lpt} wei of LPT at the end of chain round"
                               f" {line['chain_round']} once its sales are taken out, its cash {cash['lpt_wei']}")
    return None


def reconcile(s: scenario.Scenario, run: dict, acts: list[dict], rounds: list[dict]) -> dict:
    """The record's outcome: RECONCILED, or the first of the four failures
    found, in round order (formats/README.md)."""
    live = run["way"] == "live"
    if run.get("candidate") != s.candidate:
        return outcome(INCOMPLETE, None, f"run.json names the candidate {run.get('candidate')!r}, its file"
                                         f" {s.candidate!r}")
    found = holds_together(s, run, acts, rounds)
    if found:
        return outcome(INCOMPLETE, None, f"the record does not hold together: {found}")
    by_round = by_round_of(acts)
    if live and any(o.validator for o in s.orchestrators) and run.get("voted") is None:
        return outcome(INCOMPLETE, None, "the record holds no votes read from the chain (run.json's voted), so its votes"
                                         " cannot be checked against what the chain took")
    scored_differ = scored(s, acts, rounds, run)
    left: dict[tuple[str, str], int] = {}
    by_chain = {x["chain_round"]: x for x in rounds}
    for i, line in enumerate(rounds):
        r = i + 1
        if line["round"] != r:
            return outcome(INCOMPLETE, r, f"the record has no line for round {r}")
        # booked less settled to date, by app and node: the acts to this round, the lines to this one
        this = by_round.get(r, [])
        mine = this + ([x for rr in by_round if rr < 1 for x in by_round.get(rr)] if r == 1 else [])
        for key, v in balance(mine, [line]).items():
            left[key] = left.get(key, 0) + v
        for (app, node), v in left.items():
            if v < 0:
                return outcome(SETTLED_OVER_BOOKED, r, f"{app} settled {-v} micro-USDC more on {node} than it booked")
        fees = {n: o["fees"] for n, o in line["orchestrators"].items()}
        stake = {n: int(o["stake_wei"]) for n, o in line["orchestrators"].items()}
        calc = figures.round_figures(line["chain_round"], fees, stake, s.in_force(r),
                                     {n: tickets_of(o) for n, o in line["orchestrators"].items()}, rules=s.candidate)
        for n, o in line["orchestrators"].items():
            for figure in ("kept", "eligible_wei"):
                if o[figure] != calc["nodes"][n][figure]:
                    return outcome(CALCULATOR_DIFFERS, r, f"{n}'s {figure} is {o[figure]}, the calculator's"
                                                          f" {calc['nodes'][n][figure]}")
        if line["capped_wei"] != calc["capped_wei"]:
            return outcome(CALCULATOR_DIFFERS, r, f"capped_wei is {line['capped_wei']}, the calculator's {calc['capped_wei']}")
        found = minted(line, this, by_chain, s.in_force, rules=s.candidate)
        if found:
            return outcome(found[0], r, found[1])
        if r in scored_differ:
            return outcome(CALCULATOR_DIFFERS, r, scored_differ[r])
        if not live:
            continue
        shown = run["explorer"]["rounds"].get(str(line["chain_round"]))
        if shown is None:
            return outcome(INCOMPLETE, r, f"the explorer showed nothing for chain round {line['chain_round']}")
        # A node that enters later is not registered before its round, and the explorer does not list it.
        entered = {o.name for o in s.orchestrators if o.enter_round <= r}
        for n, o in line["orchestrators"].items():
            if n not in entered:
                continue
            for figure, field in (("fees", "fees_micro_usdc"), ("stake_wei", "stake_wei"), ("eligible_wei", "eligible_wei")):
                if shown[field].get(n) != o[figure]:
                    return outcome(CALCULATOR_DIFFERS, r, f"the explorer's {field} for {n} in chain round"
                                                          f" {line['chain_round']} is {shown[field].get(n)}, the record's {o[figure]}")
        for n, o in line["orchestrators"].items():
            if n not in entered:
                continue
            for figure, field in (("fee_share_millionths", "fee_share_ppm"), ("stake_share_millionths", "stake_share_ppm")):
                if shown[field].get(n) != o[figure]:
                    return outcome(CALCULATOR_DIFFERS, r, f"the explorer's {field} for {n} in chain round"
                                                          f" {line['chain_round']} is {shown[field].get(n)}, the record's {o[figure]}")
        if shown["capped_wei"] != line["capped_wei"]:
            return outcome(CALCULATOR_DIFFERS, r, f"the explorer's capped_wei for chain round {line['chain_round']} is"
                                                  f" {shown['capped_wei']}, the record's {line['capped_wei']}")
    if len(rounds) < s.rounds:
        return outcome(INCOMPLETE, len(rounds) + 1, f"the run stopped before round {len(rounds) + 1}")
    # What a fault excuses: an app's unsettled amount on a node equal to the
    # faces of its lost cohort tickets there. Anything more, or less, is not.
    lost = lost_faces(run)
    # balance(acts, rounds): what the loop summed, the acts of rounds without a line added
    for rr in [rr for rr in by_round if rr > len(rounds)]:
        for key, v in balance(by_round.get(rr), []).items():
            left[key] = left.get(key, 0) + v
    left = {k: v for k, v in left.items() if v != lost.get(k, 0)}
    if live and s.faults:
        found = fault_happened(s, run)
        if found:
            return outcome(INCOMPLETE, None, found)
    if left:
        if len(rounds) < s.rounds + DRAIN_ROUNDS:
            return outcome(INCOMPLETE, len(rounds) + 1, "the run stopped in the drain, with booked not yet settled")
        return outcome(BOOKED_UNSETTLED, len(rounds), "; ".join(
            f"{app} booked {v} micro-USDC more on {node} than settled" + (
                f", of which {lost[(app, node)]} is its lost cohort tickets" if lost.get((app, node)) else "")
            for (app, node), v in sorted(left.items())))
    found = buyback_differs(s, run, rounds, acts)
    if found:
        return outcome(found[0], len(rounds), found[1])
    buys, compared = credited_buys(run), []
    why, differs = ledger_replay(s, acts, rounds, buys, compared=compared)
    if differs:
        return outcome(CALCULATOR_DIFFERS, differs[0], differs[1])
    # Under a candidate, a buy's credited is checked by the replay alone: a replay that stopped before
    # or among the buys has not checked them, so the record cannot be shown to be the candidate's.
    if s.candidate is not None and len(compared) < len(buys):
        return outcome(INCOMPLETE, None, f"the calculator's replay of the record checked the credited of"
                                         f" {len(compared)} of its {len(buys)} buys under the candidate: "
                                         + (why or "its other buys were not replayed"))
    # The explorer lists nodes, payers, and each node's holders on its page.
    listed = [o.name for o in s.orchestrators] + [a.name for a in s.apps] + [d.name for d in s.delegators]
    unnamed = [n for n in listed if run["explorer"]["names"].get(n) != n] if live else []
    if unnamed:
        return outcome(INCOMPLETE, len(rounds), f"the explorer does not name {', '.join(unnamed)}")
    if live and run["explorer"]["block"] < run["explorer"]["chain_block"]:
        return outcome(INCOMPLETE, len(rounds), f"the explorer's index reached block {run['explorer']['block']},"
                                                f" the chain {run['explorer']['chain_block']}")
    return outcome(RECONCILED)


def fault_happened(s: scenario.Scenario, run: dict) -> str | None:
    """A live fault that did not happen as written, named, or None: a node
    with no stop or start block, or a keeper round shorter than 50 +
    late_blocks blocks."""
    for f, got in zip(s.faults, run.get("faults") or []):
        if f.service == scenario.NODE_SERVICE and (got["stopped_block"] is None or got["started_block"] is None):
            return f"the fault of {f.node} from round {f.from_round}: the node was not stopped and started again"
        if f.service == scenario.KEEPER_SERVICE and (got["length_blocks"] is None
                                             or got["length_blocks"] < scenario.ROUND_BLOCKS + f.late_blocks):
            return (f"the keeper's fault of round {f.from_round}: the round lasted {got['length_blocks']} blocks,"
                    f" not at least {scenario.ROUND_BLOCKS + f.late_blocks}")
    if run.get("faults") is None:
        return "run.json records none of the file's faults"
    return None


def buyback_steps(rounds: list[dict], buyback: dict, acts: list[dict] | tuple = (), first: int = 1) -> list[dict]:
    """The calculator's buyback case for a run's one buy after the drain:
    in each chain round, the authority's group-1 announcements among `acts`
    (file round r is chain round first + r - 1), then every ticket the
    record settled there, as a job, so each takes the cut in force in the
    round it settled in; then each step the chain showed, at its chain round
    and time, labelled by its place in run.json."""
    steps = []
    tickets: dict[int, list[int]] = {}
    for line in rounds:
        for node in sorted(line["orchestrators"]):
            for gross, count in sorted(tickets_of(line["orchestrators"][node]).items()):
                tickets.setdefault(line["chain_round"], []).extend([gross] * count)
    fee = [a for a in acts if a["act"] == "announce" and a["group"] == "fee" and a["outcome"] == "succeeded"]
    announced = jobs = 0
    for c in sorted(set(tickets) | {first + a["round"] - 1 for a in fee}):
        for a in fee:
            if first + a["round"] - 1 == c:
                announced += 1
                steps.append({"step": f"announce-{announced}", "round": str(c), "time": "0", "action": "announce",
                              "caller": "G", "group": "1", "values": [str(v) for v in a["values"]]})
        for gross in tickets.get(c, []):
            jobs += 1
            steps.append({"step": f"job-{jobs}", "round": str(c),
                          "time": "0", "action": "job", "face_micro_usdc": str(gross)})
    for i, x in enumerate(buyback["steps"], 1):
        step = {"step": f"{x['action']}-{i}", "round": str(x["chain_round"]), "time": str(x["time"]), "action": x["action"]}
        if x["action"] == "seed":
            step.update(usdc_micro_usdc=str(buyback["pool_usdc_micro_usdc"]), lpt_wei=buyback["pool_lpt_wei"])
        steps.append(step)
    return steps


def buyback_differs(s: scenario.Scenario, run: dict, rounds: list[dict], acts: list[dict] | None = None
                    ) -> tuple[str, str] | None:
    """A run's buy against the file, the deployment and the calculator:
    the outcome code and what differs, or None. The file's [buyback] must have
    run with its seed, as a seed, a poke and a buy that was bought or refused
    (else INCOMPLETE); the split recorded must be the run's, each
    step's purchase or refusal, and what the network still held, the
    calculator's for the record's tickets and the chain's times, and what
    the buy credited the calculator's split of what it bought (else
    CALCULATOR_DIFFERS)."""
    b = run.get("buyback")
    if b is None:
        return (INCOMPLETE, "the file has [buyback] and no buy ran") if s.buyback else None
    if s.buyback is None or (b["pool_usdc_micro_usdc"], b["pool_lpt_wei"]) != (
            s.buyback.pool_usdc_micro_usdc, str(s.buyback.pool_lpt * scenario.LPT_WEI)):
        return INCOMPLETE, f"run.json's buyback pool is not the file's [buyback], {s.buyback}"
    if s.on_schedule:
        return scheduled_differs(s, run, acts, rounds)
    actions = [x["action"] for x in b["steps"]]
    if actions != list(BUYBACK_ACTIONS):
        return INCOMPLETE, f"run.json's buyback holds {actions}, not the seed, the poke and the buy"
    for x in b["steps"]:
        if x["bought"] is not None and (x["action"] != "buy" or x["refused"] is not None):
            return INCOMPLETE, f"run.json's buyback {x['action']} is recorded both refused and bought, or bought and not a buy"
    if b["steps"][-1]["refused"] is None and b["steps"][-1]["bought"] is None:
        return INCOMPLETE, "run.json's buyback holds a buy neither refused nor bought"
    found = split_differs(s, b)
    if found:
        return CALCULATOR_DIFFERS, found
    calc = case_figures(s, buyback_steps(rounds, b, acts or (), run.get("first_chain_round") or 1))
    bought = {x["step"]: {k: str(x[k]) for k in BOUGHT} for x in calc["bought"]}
    refused = {x["step"]: refusal(x) for x in calc["refused"]}
    for i, x in enumerate(b["steps"], 1):
        label = f"{x['action']}-{i}"
        got = None if x["bought"] is None else {k: str(v) for k, v in x["bought"].items()}
        for what, chain, want in (("bought", got, bought.get(label)), ("refused", x["refused"], refused.get(label))):
            if chain != want:
                return CALCULATOR_DIFFERS, (f"the {x['action']} in chain round {x['chain_round']}: the chain's {what}"
                                            f" {chain}, the calculator's {want}")
    if b["held_after_micro_usdc"] != calc["held_micro_usdc"]:
        return CALCULATOR_DIFFERS, (f"the network's USDC held after the buy is {b['held_after_micro_usdc']} on the chain,"
                                    f" the calculator's {calc['held_micro_usdc']}")
    spent = sum(x["bought"]["usdc_in_micro_usdc"] for x in b["steps"] if x["bought"])
    if b["held_before_micro_usdc"] - spent != b["held_after_micro_usdc"]:
        return CALCULATOR_DIFFERS, (f"the network held {b['held_before_micro_usdc']} before the buy and"
                                    f" {b['held_after_micro_usdc']} after, but the buys spent {spent}")
    found = credit_differs(s, b)
    return (CALCULATOR_DIFFERS, found) if found else None


def split_differs(s: scenario.Scenario, b: dict) -> str | None:
    """run.json's split against the one in force for the run, the file's
    [deployment] over the rulebook's: what differs, or None."""
    want = figures.buyback_split(s.deployment, rules=s.candidate)
    if b["split_millionths"] != want:
        return f"run.json's buyback split is {b['split_millionths']}, the run's {want}"
    return None


def credit_differs(s: scenario.Scenario, b: dict) -> str | None:
    """Each buy's `credited` against the calculator's ledger `buy` step for
    what it bought, under the run's split (figures.credited): what differs,
    or None. A buy that burned all it bought credits nothing. Under a
    candidate, what a buy credits follows from the fees before it: the
    ledger's replay of the record checks it (ledger_replay)."""
    if s.candidate is not None:
        return None
    changed = tuple(sorted(s.deployment.items()))
    for x in b["steps"]:
        if x["action"] == "buy" and x["refused"] is None and x["bought"]:
            calc = figures.credited(int(x["bought"]["lpt_out_wei"]), changed, rules=s.candidate)
            if x.get("credited") != calc:
                return (f"the buy in chain round {x['chain_round']} credited {x.get('credited')} of what it did not burn,"
                        f" the calculator's {calc}")
    return None


# --- buys on schedule -------------------------------------------------------------

def trades_of(acts: list[dict]) -> list[dict]:
    return [a for a in acts if a["act"] in TRADE_ACTS]


def market_steps(s: scenario.Scenario, run: dict, acts: list[dict], rounds: list[dict]) -> list[dict]:
    """The calculator's buyback case for a run that buys on schedule, in the
    chain's order: the seed and the poke at setup; in each chain round, the
    authority's group-1 announcements, then the trades, the tickets settled
    before the buy (its `tickets_before`), the buy and its poke, and the
    round's other tickets after them, each ticket a `job` at the chain round
    it settled in, so it takes the cut in force there. A step's time is the
    chain's (a job or an announcement takes the time before it). Labelled
    by place: `<action>-<i>` for run.json's i-th step, `trade-<i>` for the
    i-th trade, `job-<n>` and `announce-<n>` in order."""
    b = run["buyback"]
    first = run["first_chain_round"] or 1
    trades = trades_of(acts)
    tickets: dict[int, dict[int, int]] = {}
    for line in rounds:
        mine = tickets.setdefault(line["chain_round"], {})
        for o in line["orchestrators"].values():
            for g, k in tickets_of(o).items():
                mine[g] = mine.get(g, 0) + k
    fee = [a for a in acts if a["act"] == "announce" and a["group"] == "fee" and a["outcome"] == "succeeded"]
    out: list[dict] = []
    now = {"time": 0}
    counts = {"job": 0, "announce": 0}

    def add(step: dict) -> None:
        now["time"] = int(step["time"])
        out.append(step)

    def jobs(chain_round: int, by_gross: dict[int, int]) -> None:
        for gross, count in sorted(by_gross.items()):
            for _ in range(count):
                counts["job"] += 1
                add({"step": f"job-{counts['job']}", "round": str(chain_round), "time": str(now["time"]),
                     "action": "job", "face_micro_usdc": str(gross)})

    def announce(chain_round: int) -> None:
        for a in fee:
            if first + a["round"] - 1 == chain_round:
                counts["announce"] += 1
                add({"step": f"announce-{counts['announce']}", "round": str(chain_round), "time": str(now["time"]),
                     "action": "announce", "caller": "G", "group": "1", "values": [str(v) for v in a["values"]]})

    steps = b["steps"]
    rounds_seen = sorted({x["chain_round"] for x in steps} | set(tickets) |
                         {first + a["round"] - 1 for a in fee})
    for c in rounds_seen:
        announce(c)
        mine = [(i, x) for i, x in enumerate(steps, 1) if x["chain_round"] == c]
        left = dict(tickets.get(c, {}))
        for i, x in mine:
            if x["action"] == "buy":
                for j, a in enumerate(trades, 1):
                    if a["chain_round"] == c:
                        step = {"step": f"trade-{j}", "round": str(c), "time": str(a["time"]),
                                "action": "seed" if a["act"] == "mint" else "swap"}
                        step.update({k: str(a[k]) for k in ("usdc_micro_usdc", "lpt_wei") if k in a})
                        add(step)
                before = {int(g): k for g, k in x["tickets_before"].items()}
                for g, k in before.items():
                    left[g] = left.get(g, 0) - k
                jobs(c, before)
            step = {"step": f"{x['action']}-{i}", "round": str(c), "time": str(x["time"]), "action": x["action"]}
            if x["action"] == "seed":
                step.update(usdc_micro_usdc=str(b["pool_usdc_micro_usdc"]), lpt_wei=b["pool_lpt_wei"])
            add(step)
        if any(k < 0 for k in left.values()):
            raise RecordError(f"chain round {c}: a buy's tickets_before holds tickets its round line does not")
        jobs(c, left)
    return out


def market_of(s: scenario.Scenario, case: list[dict], at: int) -> dict:
    """A round line's `market`, from the calculator's case up to the market
    step whose buy is run.json's step `at` (and its poke, when there is one):
    the pool after the step, the buy or its refusal, the poke's refusal, and
    what the network still held."""
    buy, poke = f"buy-{at}", f"poke-{at + 1}"
    labels = [x["step"] for x in case]
    last = labels.index(poke) if poke in labels else labels.index(buy)
    calc = case_figures(s, case[:last + 1])
    bought = {x["step"]: x for x in calc["bought"]}
    refused = {x["step"]: x for x in calc["refused"]}
    pool = calc["pool_states"][-1]
    return {"usdc_micro_usdc": int(pool["usdc_micro_usdc"]), "lpt_wei": str(pool["lpt_wei"]),
            "spot_micro_usdc": spot(int(pool["usdc_micro_usdc"]), int(pool["lpt_wei"])),
            "buy": {k: int(bought[buy][k]) if k.endswith("micro_usdc") else str(bought[buy][k]) for k in MARKET_BUY}
            if buy in bought else None,
            "refused": refusal(refused.get(buy)), "poke_refused": refusal(refused.get(poke)),
            "held_micro_usdc": int(calc["held_micro_usdc"])}


def case_figures(s: scenario.Scenario, case: list[dict]) -> dict:
    """The calculator's buyback case for these steps, with the authority
    named when the steps announce, and the pool after each."""
    announces = any(x["action"] == "announce" for x in case)
    return figures.buyback(case, s.deployment, authority="G" if announces else None, observe_pool=True,
                           rules=s.candidate)


def refusal(x: dict | None) -> dict | None:
    return None if x is None else {"code": x["code"], **({"args": [str(a) for a in x["args"]]} if x.get("args") else {})}


def spot(usdc_micro_usdc: int, lpt_wei: int) -> int:
    """The pool's spot price: micro-USDC per whole LPT, floored."""
    return usdc_micro_usdc * scenario.LPT_WEI // lpt_wei if lpt_wei else 0


def scheduled_differs(s: scenario.Scenario, run: dict, acts: list[dict], rounds: list[dict]) -> tuple[str, str] | None:
    """Buys on schedule against the file, the deployment and the calculator.
    The steps must be the seed and the poke at setup, then for every round
    the record holds and one after, a buy, and a poke exactly when that buy
    was refused (else INCOMPLETE). Each buy's purchase or refusal, each
    poke's refusal, each round line's market and what the network held at
    the end must be the calculator's case for the record's trades, tickets
    and announcements at the chain's places, the split recorded the run's,
    and what each buy credited the calculator's split of what it bought
    (else CALCULATOR_DIFFERS)."""
    b = run["buyback"]
    steps = b["steps"]
    if [x["action"] for x in steps[:2]] != ["seed", "poke"] or any(x["round"] is not None for x in steps[:2]):
        return INCOMPLETE, "run.json's buyback does not start with the seed and the poke at setup"
    buys = [(i, x) for i, x in enumerate(steps, 1) if x["action"] == "buy"]
    want = [(line["round"], line["chain_round"]) for line in rounds] + [(None, rounds[-1]["chain_round"] + 1 if rounds else None)]
    if [(x["round"], x["chain_round"]) for _, x in buys] != want:
        return INCOMPLETE, (f"run.json's buys are at (round, chain round) {[(x['round'], x['chain_round']) for _, x in buys]}:"
                            " not one in each round the record holds and one in the chain round after")
    for i, x in buys:
        if x["refused"] is None and x["bought"] is None:
            return INCOMPLETE, f"the buy in chain round {x['chain_round']} is neither refused nor bought"
        poked = i < len(steps) and steps[i]["action"] == "poke" and steps[i]["chain_round"] == x["chain_round"]
        if poked != (x["refused"] is not None):
            return INCOMPLETE, f"the buy in chain round {x['chain_round']} is {'' if poked else 'not '}followed by a poke"
    if len(steps) != 2 + len(buys) + sum(1 for _, x in buys if x["refused"] is not None):
        return INCOMPLETE, "run.json's buyback holds steps other than the seed, the poke, the buys and their pokes"
    found = split_differs(s, b)
    if found:
        return CALCULATOR_DIFFERS, found
    case = market_steps(s, run, acts, rounds)
    try:
        calc = case_figures(s, case)
    except ValueError as error:
        return CALCULATOR_DIFFERS, f"the calculator refused the run's market steps: {error}"
    bought = {x["step"]: {k: str(x[k]) for k in BOUGHT} for x in calc["bought"]}
    refused = {x["step"]: refusal(x) for x in calc["refused"]}
    for i, x in enumerate(steps, 1):
        label = f"{x['action']}-{i}"
        got = None if x["bought"] is None else {k: str(v) for k, v in x["bought"].items()}
        for what, chain, want in (("bought", got, bought.get(label)), ("refused", x["refused"], refused.get(label))):
            if chain != want:
                return CALCULATOR_DIFFERS, (f"the {x['action']} in chain round {x['chain_round']}: the chain's {what}"
                                            f" {chain}, the calculator's {want}")
    trades = trades_of(acts)
    for a in sales_of(acts, {o.name for o in s.orchestrators}):  # an operator's sale to the pool received what the case gives it
        want = trade_received(case, calc, trades.index(a) + 1, a)["usdc_out_micro_usdc"]
        if a["usdc_out_micro_usdc"] != want:
            return CALCULATOR_DIFFERS, (f"{a['who']}'s sale of round {a['round']} received {a['usdc_out_micro_usdc']}"
                                        f" micro-USDC, the calculator's {want}")
    by_chain = {x["chain_round"]: i for i, x in buys}
    for line in rounds:
        want = market_of(s, case, by_chain[line["chain_round"]])
        if line.get("market") != want:
            return CALCULATOR_DIFFERS, (f"round {line['round']}'s market is {line.get('market')}, the calculator's {want}")
    if b["held_after_micro_usdc"] != calc["held_micro_usdc"]:
        return CALCULATOR_DIFFERS, (f"the network's USDC held at the end is {b['held_after_micro_usdc']} on the chain,"
                                    f" the calculator's {calc['held_micro_usdc']}")
    found = credit_differs(s, b)
    return (CALCULATOR_DIFFERS, found) if found else None
