"""The round loop every way of running shares: the file's rounds, then the
drain. A round's steps, in both ways:

0. each node entering in this round enters; then each node's address is
   published or cleared as its offers stand, and live the run waits until
   the directory and every app show it (the starting nodes publish at setup,
   which, as their registration, has no line);
1. the faults that begin or end at this round (the file's [[faults]]): a
   node stopped or started, until discovery has dropped or listed it again,
   or the keeper stopped for its late blocks;
2. the views;
3. every app decides from what it sees and the world does its jobs (the
   apps that send at once first, together);
4. every orchestrator and delegator decides from the round's view and the
   world does their acts on stake (strategies.py), the validators first;
   a node that is down decides nothing, as operator or as validator; then
   each node left with no offer clears its address, and the run waits
   once, live, until the directory and every app show the round's changes;
5. the authority's announcements of the round (the file's [[announcements]]);
6. the market step, with [buyback] buys = "on_schedule": the chain's clock
   moves one TWAP interval, each trader's trades of the round, then one buy,
   and a poke when the buy was refused. The operators' sales, decided at
   step 4, are made here in the file's order of operators: to the pool
   after the trades and before the buy, or else at the file's stated price;
7. the round ends: the world's read of it becomes its line of the record
   (record.py). Live, the explorer's figures for the round before are
   looked for while this round's end is waited for, and join the record
   once read; any still unread are waited for once the rounds are over.

A drain round runs steps 1 and 6 only, and one more market step follows the
last round played.
"""
from __future__ import annotations

import dataclasses

import record
import scenario
import strategies
import world as world_

QUIET_AFTER = 20  # a longer run prints every tenth of its rounds
# The record's round lines, how many there were, the scores by node read
# from them, and the last nodes the world showed with those scores added.
SCORES: list = [None, 0, {}, None, None]
# Each operator's own record of the rounds the record has a line for, as
# operator_view gives it: the record it was read from, and by node its entries.
OWN: list = [None, {}]


def play(s: scenario.Scenario, world, rec: record.Record, say=print) -> None:
    """The file's rounds, then the drain, in any world: in each round every
    app decides from what it sees and the world does its acts.
    Every participant decides from the file without its owners."""
    s = scenario.unowned(s)
    for r in range(1, s.rounds + 1):
        # A node entering in this round starts, registers, bonds its own stake
        # and makes its offers before any participant sees the round.
        for o in s.orchestrators:
            if o.enter_round == r > 1:
                for act, came in world.enter(o):
                    rec.act(record.stake_line(r, act, came["outcome"], came["code"], came["results"]))
                say(f"  round {r}: {o.name} entered: " + "; ".join(f"{a['act']} {a.get('capability', '')}".strip()
                                                                  + ("" if a["outcome"] == "succeeded" else f" refused {a['code']}")
                                                                  for a in rec.by_round[r] if a["who"] == o.name))
        addressed(world, rec, r)
        for f, act in record.fault_lines(s, r):
            world.fault(r, f, act)
            rec.act(record.fault_line(r, f, act))
        # The apps that send at once decide first, and all their jobs go
        # together; then each other app, in the file's order, one job after another.
        at_once = [a for a in s.apps if a.send == scenario.AT_ONCE]
        batch = [act for app in at_once for act in jobs_of(app, world, rec, s, r)]
        if batch:
            for act, done in zip(batch, world.apply_at_once(batch)):
                rec.act(record.job_line(r, act, done["outcome"], done["code"], done["booked_micro_usdc"]))
        for app in s.apps:
            if app.send == scenario.AT_ONCE:
                continue
            ended = False  # a gateway app's task no node offers: its later steps are not sent
            for act in jobs_of(app, world, rec, s, r):
                if act.step > 1 and ended:
                    continue
                done = world.apply(act)
                rec.act(record.job_line(r, act, done["outcome"], done["code"], done["booked_micro_usdc"]))
                ended = done["outcome"] != "succeeded"
                if act.step and ended and done["code"] != "no_offering":
                    # Any other refusal of a gateway call would end its task in one way of running and not
                    # the other (a node's slot, a gateway's error): the run stops rather than reconcile less.
                    raise record.RecordError(f"{app.name}'s call {act.step} of a task in round {r}, to {act.to},"
                                             f" was refused {done['code']}: a gateway app's task ends only where"
                                             " no node offers it")
        # The validators first: each opts in once its node's own bond counts,
        # and votes while a member, so every claim of the round reads the round's votes.
        # A validator whose node is down acts in none of its down rounds: an
        # opt-in due then is made, late, in the round the node is back.
        validating = [o for o in s.orchestrators if o.validator and o.enter_round <= r and not s.down(o.name, r)]
        do(world, rec, r, {o.name: ([strategies.opt_in(o)] if r == strategies.opt_in_made(s, o) else [])
                           + strategies.validate(s, o, seen(world, rec, o.name), lambda purpose, n=o.name: s.draw(n, r, purpose))
                           for o in validating})
        decided = {o.name: [] if s.down(o.name, r) else
                   strategies.operate(o, operator_view(o, world, rec, r), lambda purpose, n=o.name: s.draw(n, r, purpose))
                   for o in s.orchestrators if o.enter_round <= r}
        # A sale is decided with the operator's acts and made at the market step.
        sales = [a for o in s.orchestrators for a in decided.get(o.name, []) if a.act == world_.SELL]
        decided = {n: [a for a in acts if a.act != world_.SELL] for n, acts in decided.items()}
        decided.update({d.name: strategies.delegate(d, seen(world, rec, d.name), lambda purpose, n=d.name: s.draw(n, r, purpose))
                        for d in s.delegators})
        do(world, rec, r, decided)
        addressed(world, rec, r)
        for a in s.announced(r):
            done = world.announce_group(a)
            rec.act(record.announce_line(a, done["outcome"], done["code"]))
            if done["outcome"] != "succeeded":
                raise record.RecordError(f"the {a.group} announcement of round {r} was refused {done['code']}")
        market(s, world, rec, r, sales)
        line = rec.round(r, world.end_round())
        explored(world, rec)
        if s.rounds <= QUIET_AFTER or r % (s.rounds // 10) == 0 or r == s.rounds:
            say(f"  round {r} ({rounds_of(rec)} {line['chain_round']}): {rec.jobs(r)} job(s),"
                f" fees settled {line['fees_micro_usdc']:,} micro-USDC, carried {line['carried_micro_usdc']:,}")
            if s.delegators or any(o.strategy != "hold" for o in s.orchestrators):
                say(stake_summary(line, rec.by_round.get(r, [])))
            moves = offer_summary(rec.by_round.get(r, []), line)
            if moves:
                say(moves)
    drained = 0
    while rec.unsettled() and drained < record.DRAIN_ROUNDS:
        drained += 1
        r = s.rounds + drained
        market(s, world, rec, r)
        line = rec.round(r, world.end_round())
        explored(world, rec)
        say(f"  drain, round {r} ({rounds_of(rec)} {line['chain_round']}): fees settled {line['fees_micro_usdc']:,},"
            f" carried {line['carried_micro_usdc']:,}")
    market(s, world, rec, None)
    explored(world, rec, last=True)


def rounds_of(rec: record.Record) -> str:
    """What a round line's chain_round is called on the console: a fast run has no chain."""
    return "model round" if rec.run.get("way") == "fast" else "chain round"


def addressed(world, rec: record.Record, r: int) -> None:
    """Each node's address the world published or cleared since it was last
    asked, as the record's lines."""
    for line in world.address(r):
        rec.act(line)


def explored(world, rec: record.Record, last: bool = False) -> None:
    """The explorer's figures of ended rounds the world has read since the
    last look, into the record; with `last`, the last round's too."""
    for chain_round, figures in world.explored(last):
        rec.explorer(chain_round, figures)


def jobs_of(app: scenario.App, world, rec: record.Record, s: scenario.Scenario, r: int) -> list:
    """An app's jobs for round r, from what it sees and, in `me`, its own
    record of where it last paid for each capability."""
    view = seen(world, rec, app.name)
    view = dataclasses.replace(view, me={**view.me, "last_paid": dict(rec.last_paid.get(app.name, {}))})
    return strategies.decide(app, view, lambda purpose: s.draw(app.name, r, purpose))


def seen(world, rec: record.Record, name: str):
    """What a participant sees at the round's start: the world's view, each
    node with its score in each ended round of the run, oldest first, as the
    record read it at the round's end (10^6 in a file without validators).
    Both ways take it from the record, so they show the same."""
    view = world.view(name)
    if SCORES[0] is not rec.rounds or SCORES[1] != len(rec.rounds):  # read once a round
        SCORES[:] = [rec.rounds, len(rec.rounds), {n: tuple(line["orchestrators"][n].get("score", scenario.MILLION) for line in rec.rounds)
                           for n in (rec.rounds[0]["orchestrators"] if rec.rounds else ())}, None, None]
    if SCORES[3] is not view.nodes:  # the same nodes, shown to every participant of the round, are scored once
        SCORES[3:] = [view.nodes, {n: dataclasses.replace(v, scores_by_round_millionths=SCORES[2].get(n, ()))
                                   for n, v in view.nodes.items()}]
    return dataclasses.replace(view, nodes=SCORES[4])


def market(s: scenario.Scenario, world, rec: record.Record, r: int | None, sales: list | tuple = ()) -> None:
    """Step 6, the market step: when the file buys on schedule, in the file's
    round r (the trades of that round, then its sales to the pool), a drain
    round past the file's last, or None, the round after the last played
    (no trades); otherwise the round's sales at the file's stated price. The
    sales in the order given; only the fast way sells (a live run refuses an
    operator's cash)."""
    if s.on_schedule:
        trades = [(t.name, x) for t in s.traders for x in s.trades(t, r)] if r is not None and r <= s.rounds else []
        for line in world.market(r, trades, sales) if sales else world.market(r, trades):
            rec.act(line)
        return
    for act in sales:
        rec.act(world.sell(r, act))


def operator_view(o: scenario.Orchestrator, world, rec: record.Record, r: int):
    """An operator's view, with its own record in `me`: `own_by_round`, one
    entry per file round from the one it entered in to this one, oldest first:
    its jobs served and booked by capability, its cost (the round line's, and
    for this round its jobs served at the file's cost) and its switches."""
    view = seen(world, rec, o.name)
    if OWN[0] is not rec:
        OWN[:] = [rec, {}]
    done = OWN[1].setdefault(o.name, [])  # its entries of the rounds with a line, which do not change
    rr = done[-1]["round"] + 1 if done else o.enter_round
    lines = {}
    for line in reversed(rec.rounds):
        if line["round"] < rr:
            break
        lines[line["round"]] = line
    while rr < r and rr in lines:
        done.append(own_round(o, rec, rr, lines[rr]["orchestrators"][o.name]))
        rr += 1
    own = done + [own_round(o, rec, x, lines[x]["orchestrators"][o.name] if x in lines else None) for x in range(rr, r + 1)]
    cash = {}
    if o.cash_micro_usdc is not None:
        # Its cash, loss and LPT on hand at the round's start, from its round lines' `cash` (both ways read the record).
        last = rec.rounds[-1]["orchestrators"][o.name] if rec.rounds else None
        cash = {"cash_micro_usdc": last["cash"]["held"] if last else o.cash_micro_usdc,
                "loss_micro_usdc": max(0, last["cost"] - last["cash"]["received"]) if last else 0,
                "lpt_wei": int(last["cash"]["lpt_wei"]) if last else 0}
    return dataclasses.replace(view, me={**view.me, "own_by_round": own, **cash})


def own_round(o: scenario.Orchestrator, rec: record.Record, rr: int, node: dict | None) -> dict:
    """An operator's entry of round rr in its own record: its jobs served and
    booked by capability, its cost (the round line's, `node`, else its jobs
    served at the file's cost) and its switches."""
    served, booked = {}, {}
    for a in rec.by_round.get(rr, []):
        if a["act"] == "job" and a["to"] == o.name:
            booked[a["capability"]] = booked.get(a["capability"], 0) + a["booked_micro_usdc"]
            if a["outcome"] == "succeeded":
                served[a["capability"]] = served.get(a["capability"], 0) + 1
    costs = {x.capability: x.cost_micro_usdc for x in o.offers + o.may_offer}
    return {"round": rr, "served": served, "booked_micro_usdc": booked,
            "cost_micro_usdc": node["cost"] if node else sum(costs[c] * n for c, n in served.items()),
            "switches": len(node.get("switches", [])) if node else 0}


def offer_summary(acts: list[dict], line: dict) -> str:
    """A round's acts on offers and terms, in a line, and the switches."""
    said = []
    for a in acts:
        if a["act"] in ("offer", "withdraw-offer", "set-cut", "set-fee-share"):
            what = {"offer": lambda: f"offers {a['capability']} at {a['price_micro_usdc']:,}",
                    "withdraw-offer": lambda: f"withdraws {a['capability']}",
                    "set-cut": lambda: f"sets its reward cut to {a['cut_millionths']:,}",
                    "set-fee-share": lambda: f"sets its fee share to {a['kept_millionths']:,}"}[a["act"]]()
            said.append(f"{a['who']} {what}" + ("" if a["outcome"] == "succeeded" else f" (refused {a['code']})"))
    moved = [f"{n} switched {x['from']} to {x['to']}" for n, o in line["orchestrators"].items() for x in o.get("switches", [])]
    return "    " + "; ".join(said + moved) if said or moved else ""


def do(world, rec: record.Record, r: int, decided: dict[str, list]) -> None:
    """Each participant's acts on stake or as a validator, done by the world
    and recorded, one line each."""
    if any(decided.values()):
        done = world.apply_all(decided)
        for who, acts in decided.items():
            for act, came in zip(acts, done.get(who, [])):
                rec.act(record.stake_line(r, act, came["outcome"], came["code"], came["results"]))


def share(millionths: int | None) -> str:
    return "n/a" if millionths is None else f"{millionths / 10**4:.2f}%"


def stake_summary(line: dict, acts: list[dict]) -> str:
    """A round's stake and rewards in a few lines: each node's two shares and
    mint, then what the round's acts on stake did."""
    out = "    " + "; ".join(f"{n} fee share {share(o['fee_share_millionths'])}, stake share"
                             f" {share(o['stake_share_millionths'])}, minted {int(o['minted_wei']) / 10**18:,.3f} LPT"
                             for n, o in line["orchestrators"].items())
    stake = [a for a in acts if a["act"] != "job"]
    if stake:
        moved = [a for a in stake if a["act"] == "transfer" and a["outcome"] == "succeeded"]
        done = lambda act: sum(1 for a in stake if a["act"] == act and a["outcome"] == "succeeded")  # noqa: E731
        refused = sorted({a["code"] for a in stake if a["outcome"] != "succeeded"})
        out += (f"\n    {len(moved)} transfer(s), {sum(int(a['amount_wei']) for a in moved) / 10**18:,.0f} LPT;"
                f" {done('claim')} claim(s); {done('withdraw-parts')} withdrawal(s) of parts;"
                f" refused: {', '.join(refused) or 'none'}")
    return out
