"""The run report: one HTML page beside a run record that a person opens in
a browser, with no network and no script, to see what the run showed.

It leads with the outcome and, in plain sentences, the fees, each node's
stake against its fees, the reward minted and left unpaid, and the
stand-ins that matter for reading it; then the figures a person would
quote, the charts by node and the tables by round and for the run. Each
section's function says what it shows.

Every figure is the record's, and every figure a rule defines is the
calculator's: kept, eligible_wei and capped_wei come from figures.py for
the record's fees, stake and tickets, and a delegator's or an operator's
LPT from the calculator's ledger replaying the record's acts. Where the
record's own figure differs from the calculator's, the page says so in
that round. Nothing here computes a rule.

The page carries its figures as a JSON block. `verify` makes the figures
again from the record and the calculator, checks the block against them,
and checks the page is exactly the one those figures give, so a changed
digit anywhere fails.
"""
from __future__ import annotations

import ast
import html
import json
import re
from pathlib import Path

import figures
import record
import scenario
import strategies

NAME = "report.html"
LPT = scenario.LPT_WEI
MILLION = scenario.MILLION
SAYS = {
    record.RECONCILED: "every amount the apps paid is accounted for, and the rule figures match the independent calculator",
    record.BOOKED_UNSETTLED: "when the run ended, an app had booked jobs on a node that were never paid for",
    record.SETTLED_OVER_BOOKED: "an app paid a node more than its jobs explain",
    record.CALCULATOR_DIFFERS: "a figure the run read differs from the independent calculator's for the same fees and stake",
    record.INCOMPLETE: "the run stopped early, or its record does not hold together",
}
NEAR = 50000  # a stake share within 5 points of the fee share is "near" it, in the page's first lines
FEW = 4  # up to this many nodes, the first lines and the tiles name each node; past it they count them
WIDE = 8  # up to this many nodes, the offers table has a column for each; past it each node's offers are in its pop-up
# A changed parameter as record.stand_ins lists it, and the wait it shortens in words.
CHANGED = re.compile(r"^([a-z_]+) (\d+), not the rulebook's (\d+) \(\[deployment\]\)$")
WAITS = {"reward_delay_rounds": "the reward delay", "unbonding_period_rounds": "the unbonding period"}
# A stand-in that names a field first, as the runs list it: "cost_micro_usdc, the file's assumed cost of a job".
NAMED = re.compile(r"^([a-z]+_[a-z_]+), (.+)$")
# The older-format reader's reason when a record's keys are not the ones it expects.
KEYS = re.compile(r"^(.+): keys (\[.*\]), expected (\[.*\])$")
# What the capped amount is, said the same way in the first lines, the tile and the reward section.
CAPPED_SAID = "what the stake cap and rounding left unpaid, and the whole part in rounds with no fees or no stake"


def unpaid(t: dict) -> str:
    """The capped reward of the run, said plainly beside what was minted."""
    return f"{lpt(t['capped_wei'])} LPT capped, never paid: {CAPPED_SAID}"


# --- reading ----------------------------------------------------------------------

def load(folder: Path) -> tuple[scenario.Scenario | None, dict, list[dict], list[dict], str | None]:
    """The record by today's reader; when it refuses the record, the files as
    they are, with the reader's reason. The scenario is None when unreadable."""
    folder = Path(folder)
    try:
        s, run, acts, rounds = record.read(folder)
        return s, run, acts, rounds, None
    except (record.RecordError, scenario.ScenarioError) as error:
        refused = str(error)
    try:
        s = scenario.read(folder / "scenario.toml")
    except scenario.ScenarioError:
        s = None
    run = json.loads((folder / "run.json").read_text())
    return s, run, record.read_lines(folder / "acts.jsonl"), record.read_lines(folder / "rounds.jsonl"), refused


def lacks(rounds: list[dict], run: dict) -> list[str]:
    """What an older record does not hold, in words."""
    nodes = [o for line in rounds for o in line["orchestrators"].values()]
    out = []
    if any("tickets_micro_usdc" not in o for o in nodes):
        out.append("tickets by face, so kept is the record's own figure, not split ticket by ticket again here")
    if any("minted_wei" not in o for o in nodes):
        out.append("minted LPT: nodes did not claim in runs of its format")
    if any("fee_share_millionths" not in o for o in nodes):
        out.append("fee and stake shares, so they are its fees and stake over the round's, in millionths, floored,"
                   " as newer records carry them")
    if any(set(x) != set(record.EXPLORER_ROUND) for x in run.get("explorer", {}).get("rounds", {}).values()):
        out.append("the explorer's shares")
    return out


def holders_lpt(s: scenario.Scenario, acts: list[dict], rounds: list[dict], buys: list[dict] | tuple = ()
                ) -> tuple[dict | None, str | None]:
    """Each holder's LPT reward over the run, the calculator's: what its parts
    withdrawn in the run and those still to withdraw of the rounds claimed in
    it come to, the node parts the calculator's ledger stores for it. It is
    checked against the record first: the ledger refuses none of the
    record's acts, each node's stake is the record's in every round, and
    each withdrawal of parts is what the chain paid (record.ledger_replay).
    The buys that credited Claims, `buys`, are steps of the ledger, so a part
    holds what R-28 adds. Or None and the reason."""
    parts: dict[str, int] = {}
    _, why, differs = record.ledger_replay(s, acts, rounds, buys, parts)
    if why or differs:
        return None, why or differs[1]
    return {h: parts.get(h, 0) for h in [o.name for o in s.orchestrators] + [d.name for d in s.delegators]}, None


def accounts(s: scenario.Scenario, acts: list[dict], rounds: list[dict], buys: list[dict] | tuple = ()
             ) -> tuple[dict | None, str | None]:
    """What each participant paid and received over the run, USDC and LPT
    kept apart, every figure a rule defines the calculator's. An app: what it
    paid (its settlements, read), and of that what went to its own owner's
    nodes and what to the network (R-03's split of each ticket, at the node
    cut in force where it was redeemed). A node: its fees, what its payout
    kept of its half after its fee share (R-03, R-24) and its assumed cost.
    Every holder, a node's operator among them: its USDC fee parts and its
    LPT, the reward cut to its node's payout, its parts of its nodes' claims
    and of the validator pay of their member rounds (R-14), each as though
    withdrawn when the run ends: the ledger replaying the record with every
    claim, validator mint and withdrawal, less the ledger with none; and,
    under a candidate that bonds, a node's bought bonds, the replay's, as its
    operator's LPT. Or None and the reason."""
    got, why = holders_lpt(s, acts, rounds, buys)
    if got is None:
        return None, why
    steps, _ = record.ledger_steps(s, acts, rounds, buys)
    after = max(rounds[-1]["chain_round"] + 1, int(steps[-1]["round"]))  # a buy after the drain may be later
    holders = [o.name for o in s.orchestrators] + [d.name for d in s.delegators]
    nodes = [o.name for o in s.orchestrators]
    chain_rounds = [line["chain_round"] for line in rounds]
    claimed = sorted({(a["node"], a["earned_round"]) for a in acts if a["act"] == "claim" and a["outcome"] == "succeeded"})
    members = {str(line["chain_round"]): line["members"] for line in rounds if line.get("members")}
    fees_drawn = {(a["who"], a["node"], e) for a in acts if a["act"] == "withdraw-fees" and a["outcome"] == "succeeded"
                  for e in a["earned_rounds"]}
    drawn = {(a["who"], a["node"], e) for a in acts if a["act"] == "withdraw-parts" and a["outcome"] == "succeeded"
             for e in a["earned_rounds"]}
    end = [{"round": str(after), "action": "withdraw_parts", "holder": h, "node": n, "rounds": [str(e)]}
           for h in holders for n, e in claimed if (h, n, e) not in drawn]
    end += [{"round": str(after), "action": "mint_shares", "earned_round": r} for r in members]
    end += [{"round": str(after), "action": "withdraw_validator_parts", "holder": h, "node": n,
             "rounds": [r for r in members if n in members[r]]}
            for h in holders for n in nodes if any(n in m for m in members.values())]
    if any(a["act"] == "set-fee-share" and a["outcome"] == "succeeded" for a in acts):
        end += [{"round": str(after), "action": "withdraw_fees", "holder": h, "node": n,
                 "rounds": [str(r) for r in chain_rounds if (h, n, r) not in fees_drawn]} for h in holders for n in nodes]
    try:
        every = record.ledger(s, steps + end, members)
        bare = record.ledger(s, [x for x in steps if x["action"] not in ("claim", "withdraw_parts")], members)
    except ValueError as error:
        return None, f"the calculator refused the replay of the record's acts: {error}"
    refused = [x for x in every["refused"] if int(x["step"]) > len(steps)]
    if refused:
        return None, f"the calculator refuses {len(refused)} of the withdrawals at the run's end, the first with {refused[0]['code']}"
    paid = every["paid_micro_usdc"]
    parts = every.get("fees_withdrawn_micro_usdc", {})
    faces = {o.name: o.face_micro_usdc for o in s.orchestrators}
    owners = {x.name: x.owner for x in (*s.orchestrators, *s.apps, *s.delegators)}
    network_of: dict[tuple, int] = {}

    def to_network(face: int, r: int) -> int:
        """The network's share of one ticket of this face settled in the file's round r (R-03), the calculator's."""
        changed = s.in_force(r)
        key = (face, tuple(sorted(changed.items())))
        if key not in network_of:
            network_of[key] = face - figures.round_figures(1, {"n": face}, {"n": 0}, changed, {"n": {face: 1}},
                                                           rules=s.candidate)["nodes"]["n"]["kept"]
        return network_of[key]
    out = {}
    for a in s.apps:
        spent = network = own = 0
        for line in rounds:
            for n, v in line["apps"][a.name]["settled"].items():
                face = faces[n]
                spent += v
                network += v // face * to_network(face, line["round"]) + (v % face)
                own += v if a.owner is not None and owners.get(n) == a.owner else 0
        out[a.name] = {"kind": "app", "owner": a.owner, "usdc_paid": spent, "usdc_network": network,
                       "usdc_to_own_nodes": own}
    # Under a candidate that bonds, what each buy bonded to a node, held by the node's own address: the
    # replay holds it in the node's bonds, not its balance, so the two ledgers above leave it out of both.
    bonded = {h: sum(int(x.get(record.BONDED, {}).get(h, 0)) for x in every.get("bought_wei", {}).values())
              for h in holders}
    for h in holders:
        lpt_wei = int(every["lpt_wei"].get(h, 0)) - int(bare["lpt_wei"].get(h, 0)) + bonded[h]
        row = {"kind": "orchestrator" if h in faces else "delegator", "owner": owners[h], "lpt_wei": str(lpt_wei),
               "usdc_fee_parts": int(parts.get(h, 0))}
        if h in faces:
            row.update(usdc_fees=sum(line["orchestrators"][h]["fees"] for line in rounds),
                       usdc_kept=int(paid.get(h, 0)), cost=sum(line["orchestrators"][h]["cost"] for line in rounds))
        out[h] = row
    return out, None


def owners_of(s: scenario.Scenario, every: dict) -> list[dict]:
    """Each owner the file names, in the file's order, with its accounts and
    their figures together: what its apps paid, to its own nodes and to the
    network; what its nodes kept and its holders were paid in fee parts; its
    nodes' assumed cost; its LPT; and its USDC net, received less paid and cost."""
    out: dict[str, dict] = {}
    for x in (*s.orchestrators, *s.apps, *s.delegators):
        if x.owner is None:
            continue
        o = out.setdefault(x.owner, {"owner": x.owner, "accounts": [], "usdc_paid": 0, "usdc_network": 0,
                                     "usdc_to_own_nodes": 0, "usdc_kept": 0, "usdc_fee_parts": 0, "cost": 0, "lpt_wei": 0})
        o["accounts"].append(x.name)
        for k in ("usdc_paid", "usdc_network", "usdc_to_own_nodes", "usdc_kept", "usdc_fee_parts", "cost"):
            o[k] += every[x.name].get(k, 0)
        o["lpt_wei"] += int(every[x.name].get("lpt_wei", 0))
    for o in out.values():
        o["usdc_net"] = o["usdc_kept"] + o["usdc_fee_parts"] - o["usdc_paid"] - o["cost"]
        o["lpt_wei"] = str(o["lpt_wei"])
    return list(out.values())


# --- the figures --------------------------------------------------------------------

def figures_of(folder: Path) -> dict:
    """Every figure the page shows, from the record and the calculator."""
    s, run, acts, rounds, refused = load(folder)
    out = {"name": run.get("name"), "way": run.get("way"), "rounds": run.get("rounds"),
           **({"candidate": run["candidate"]} if run.get("candidate") is not None else {}),
           "first_chain_round": run.get("first_chain_round"), "outcome": run.get("outcome"),
           "reconciled_again": None, "refused": refused, "lacks": lacks(rounds, run) if refused else [],
           "nodes": [], "per_round": [], "run": None, "unsettled": [], "never_minted": None,
           "buyback": None, "market": None, "changes": [], "faults": [], "delegators": None, "delegators_why": None,
           "delegators_usdc": None, "mint_differs": [], "stand_ins": run.get("stand_ins", []),
           "warnings": run.get("warnings", []), "offers": None,
           "validators": None, "owners": None, "apps": []}
    if s is not None and refused is None:
        out["reconciled_again"] = record.reconcile(s, run, acts, rounds)
    if not rounds:
        out["delegators_why"] = "the record has no round lines"
        return out
    nodes = list(rounds[0]["orchestrators"])
    out["nodes"] = nodes
    claims = {}  # (node, earned chain round): minted
    for a in acts:
        if a["act"] == "claim" and a["outcome"] == "succeeded":
            claims[(a["node"], a["earned_round"])] = claims.get((a["node"], a["earned_round"]), 0) + int(a["minted_wei"])
    for line in rounds:
        o = line["orchestrators"]
        fees = {n: o[n]["fees"] for n in nodes}
        stake = {n: int(o[n]["stake_wei"]) for n in nodes}
        tickets = {n: record.tickets_of(o[n]) for n in nodes} if all("tickets_micro_usdc" in o[n] for n in nodes) else None
        calc = figures.round_figures(line["chain_round"], fees, stake, s.in_force(line["round"]) if s else {}, tickets,
                                     rules=s.candidate if s else None)
        total_fees, total_stake = sum(fees.values()), sum(stake.values())
        row = {"round": line["round"], "chain_round": line["chain_round"], "drain": line["round"] > (out["rounds"] or 0),
               "fees": total_fees, "capped_wei": calc["capped_wei"], "differs": [], "nodes": {}}
        if line["capped_wei"] != calc["capped_wei"]:
            row["differs"].append(f"capped_wei: the record {line['capped_wei']}, the calculator {calc['capped_wei']}")
        for n in nodes:
            kept = calc["nodes"][n]["kept"] if tickets is not None else o[n]["kept"]
            if kept != o[n]["kept"]:
                row["differs"].append(f"{n}'s kept: the record {o[n]['kept']}, the calculator {kept}")
            if o[n]["eligible_wei"] != calc["nodes"][n]["eligible_wei"]:
                row["differs"].append(f"{n}'s eligible_wei: the record {o[n]['eligible_wei']},"
                                      f" the calculator {calc['nodes'][n]['eligible_wei']}")
            fs = o[n]["fee_share_millionths"] if "fee_share_millionths" in o[n] else record.share(fees[n], total_fees)
            ss = o[n]["stake_share_millionths"] if "stake_share_millionths" in o[n] else record.share(stake[n], total_stake)
            row["nodes"][n] = {"fees": fees[n], "kept": kept, "network": fees[n] - kept, "cost": o[n]["cost"],
                               "profit": kept - o[n]["cost"], "stake_wei": str(stake[n]), "fee_share": fs,
                               "stake_share": ss, "reward_share": None if fs is None or ss is None else min(fs, ss),
                               "eligible_wei": calc["nodes"][n]["eligible_wei"],
                               "minted_wei": str(claims.get((n, line["chain_round"]), 0)), "mint_checked": True,
                               "claimed": (n, line["chain_round"]) in claims}
        row["kept"] = sum(x["kept"] for x in row["nodes"].values())
        row["network"] = total_fees - row["kept"]
        row["eligible_wei"] = str(sum(int(x["eligible_wei"]) for x in row["nodes"].values()))
        out["per_round"].append(row)
    per = out["per_round"]
    out["mint_differs"] = check_mints(per, rounds, acts, s.in_force if s is not None else None,
                                      rules=s.candidate if s is not None else None)
    for row in per:
        row["minted_wei"] = str(sum(int(x["minted_wei"]) for x in row["nodes"].values() if x["mint_checked"]))
    total = {k: sum(r[k] for r in per) for k in ("fees", "kept", "network")}
    for k in ("capped_wei", "eligible_wei", "minted_wei"):
        total[k] = str(sum(int(r[k]) for r in per))
    total["unclaimed_wei"] = str(sum(int(x["eligible_wei"]) for r in per for x in r["nodes"].values() if not x["claimed"]))
    total["nodes"] = {n: {k: sum(r["nodes"][n][k] for r in per) for k in ("fees", "kept", "network", "cost", "profit")}
                      for n in nodes}
    total["minted_unchecked_wei"] = str(sum(int(x["minted_wei"]) for r in per for x in r["nodes"].values()
                                            if not x["mint_checked"]))
    played = [r for r in per if not r["drain"]]
    stake_summed = sum(int(x["stake_wei"]) for r in per for x in r["nodes"].values())
    for n in nodes:
        total["nodes"][n]["eligible_wei"] = str(sum(int(r["nodes"][n]["eligible_wei"]) for r in per))
        total["nodes"][n]["minted_wei"] = str(sum(int(r["nodes"][n]["minted_wei"]) for r in per
                                                  if r["nodes"][n]["mint_checked"]))
        total["nodes"][n]["own_lpt_wei"] = None
        # Over every recorded round: the node's fees over all fees, and its round-start stake summed over all stake summed.
        total["nodes"][n]["fee_share"] = record.share(total["nodes"][n]["fees"], total["fees"])
        total["nodes"][n]["stake_share"] = record.share(sum(int(r["nodes"][n]["stake_wei"]) for r in per),
                                                 stake_summed)
    total["played_rounds"] = len(played)
    out["run"] = total
    out["buyback"] = buyback(s, run, acts, rounds, total["network"])
    out["market"] = market(s, run, acts, rounds, per, total["network"])
    out["changes"] = changes(s, run, rounds)
    out["faults"] = faults(s, run, acts, rounds, per)
    if refused is None and s is not None:
        out["unsettled"] = [{"app": app, "node": node, "micro_usdc": v}
                            for (app, node), v in sorted(record.balance(acts, rounds).items()) if v > 0]
    # the reward delay in force in each round (R-25)
    default_delay = scenario.rulebook_parameters()["reward_delay_rounds"]
    delays = [(s.in_force(r["round"]) if s is not None else {}).get("reward_delay_rounds") or default_delay for r in per]
    delay = delays[0]
    last = per[-1]["chain_round"]
    closes = [r["chain_round"] + d + record.CLAIM_WINDOW for r, d in zip(per, delays)]
    out["never_minted"] = {"delay": delay, "window": record.CLAIM_WINDOW, "last_chain_round": last,
                           "first_closes": closes[0], "final_rounds": sum(1 for c in closes if c < last)}
    if len(set(delays)) > 1:  # an announcement changed it: each delay and the file round it counts from
        out["never_minted"]["delays"] = [{"from_round": r["round"], "delay": d}
                                         for i, (r, d) in enumerate(zip(per, delays)) if i == 0 or d != delays[i - 1]]
    delegators(out, s, run, acts, rounds, claims, refused)
    if s is not None and refused is None and any(x.owner for x in (*s.orchestrators, *s.apps, *s.delegators)):
        every, why = (accounts(s, acts, rounds, record.credited_buys(run)) if not out["mint_differs"]
                      else (None, out["delegators_why"]))
        out["owners"] = {"owners": owners_of(s, every) if every else None, "why": why, "accounts": every}
    out["offers"] = offers_by_round(s, acts, rounds)
    out["apps"] = apps_of(s, acts, rounds)
    if s is not None and refused is None and "members" in rounds[0]:
        out["validators"] = validators(s, acts, rounds, per)
    return out


def apps_of(s, acts: list[dict], rounds: list[dict]) -> list[dict]:
    """Each app: how its jobs reach the network, its route, its jobs sent and
    succeeded (a gateway app's in steps, with its tasks), what it booked and
    what it settled at each node."""
    out = []
    jobs_by_app: dict[str, list[dict]] = {}
    for x in acts:
        if x["act"] == "job":
            jobs_by_app.setdefault(x["who"], []).append(x)
    for a in s.apps if s is not None else ():
        jobs = jobs_by_app.get(a.name, [])
        settled: dict[str, int] = {}
        for line in rounds:
            for n, v in line["apps"].get(a.name, {}).get("settled", {}).items():
                settled[n] = settled.get(n, 0) + v
        tasks = sum(s.jobs(a, c, r) for r in range(1, s.rounds + 1) for c in a.demand_at(r)) \
            if a.via == scenario.GATEWAY else None
        out.append({"name": a.name, "via": a.via, "steps": a.steps if tasks is not None else None, "tasks": tasks,
                    "route": a.route, "jobs": len(jobs), "succeeded": sum(1 for x in jobs if x["outcome"] == "succeeded"),
                    "booked": sum(x["booked_micro_usdc"] for x in jobs), "settled": dict(sorted(settled.items()))})
    return out


def offers_by_round(s, acts: list[dict], rounds: list[dict]) -> list[dict] | None:
    """Per round, each node's offers in force at its end (capability: price),
    its switches with their cost, and the jobs refused at it by code, and
    each app's jobs unserved; None for a record from before offers."""
    if not rounds or not all("offers" in o for line in rounds for o in line["orchestrators"].values()):
        return None
    switch_cost = {o.name: o.switch_cost_micro_usdc for o in s.orchestrators} if s is not None else {}
    refused_by_round: dict[int, dict[str, dict[str, int]]] = {}  # the jobs refused, by round, node and code
    for a in acts:
        if a["act"] == "job" and a["outcome"] != "succeeded":
            mine = refused_by_round.setdefault(a["round"], {}).setdefault(a["to"] or "no node", {})
            mine[a["code"]] = mine.get(a["code"], 0) + 1
    out = []
    for line in rounds:
        refused = refused_by_round.get(line["round"], {})
        out.append({"round": line["round"],
                    "offers": {n: {c: x["price_micro_usdc"] for c, x in o["offers"].items()}
                               for n, o in line["orchestrators"].items()},
                    "down": [n for n in line["orchestrators"] if s is not None and s.down(n, line["round"])],
                    "switches": [{"node": n, **x, "cost": switch_cost.get(n, 0)}
                                 for n, o in line["orchestrators"].items() for x in o["switches"]],
                    "refused": refused, "unserved": {a: x["unserved"] for a, x in line["apps"].items() if x["unserved"]}})
    return out


def validators(s: scenario.Scenario, acts: list[dict], rounds: list[dict], per: list[dict]) -> dict:
    """The validator role over the run, each figure a rule defines the
    calculator's: its validators case for the record's opt-ins and votes
    gives each round's members and each node's score (R-11, R-13); each
    validator's standing votes at each round's end are its votes the case
    took; each claim's pay at the score it read and at 10^6 (R-08, R-11);
    each member's pay and the treasury's (R-10, R-14)."""
    stakes, steps, labels = record.validator_steps(acts, rounds)
    got = figures.scores(stakes, steps, s.deployment, rules=s.candidate)
    refused = {labels[x["step"]] for x in got["refused"]}
    seen = {labels[x["step"]][1:]: x for x in got["observed"]}
    nodes = list(rounds[0]["orchestrators"])
    kinds = {o.name: o.validator for o in s.orchestrators if o.validator}
    standing = {v: {} for v in kinds}
    by_round = []
    for line in rounds:
        r = line["round"]
        for i, a in enumerate(acts):
            if a["round"] == r and a["act"] == "vote" and i not in refused:
                standing[a["who"]][a["target"]] = a["score"]
        members = sorted(seen[(r, nodes[0])]["members"], key=str.encode)
        pay = figures.validator_pay(line["chain_round"], {m: int(line["orchestrators"][m]["stake_wei"]) for m in members},
                                    s.in_force(r), rules=s.candidate)
        by_round.append({"round": r, "drain": r > s.rounds, "members": members,
                         "scores": {n: seen[(r, n)]["score"] for n in nodes},
                         "votes": {v: dict(standing[v]) for v in kinds},
                         "pay_wei": {m: str(x) for m, x in pay["paid_wei"].items()},
                         "treasury_wei": str(pay["treasury_wei"] + pay["validators_wei"] - sum(pay["paid_wei"].values()))})
    rows = {x["chain_round"]: x for x in per}
    paid = {n: {"at_score_wei": 0, "at_full_wei": 0, "claims": 0} for n in nodes}
    for a in acts:
        if a["act"] == "claim" and a["outcome"] == "succeeded" and a["earned_round"] in rows:
            node = rows[a["earned_round"]]["nodes"]
            fees = {n: x["fees"] for n, x in node.items()}
            stake = {n: int(x["stake_wei"]) for n, x in node.items()}
            score = a.get("score", figures.SCORE)
            paid[a["node"]]["at_score_wei"] += figures.paid_at(a["earned_round"], fees, stake, a["node"], score,
                                                                s.in_force(rows[a["earned_round"]]["round"]),
                                                                rules=s.candidate)
            paid[a["node"]]["at_full_wei"] += int(node[a["node"]]["eligible_wei"])
            paid[a["node"]]["claims"] += 1
    served = {n: {"sent": 0, "failed": 0} for n in nodes}
    for a in acts:
        if a["act"] == "job" and a["to"] in served:
            served[a["to"]]["sent"] += 1
            served[a["to"]]["failed"] += a["outcome"] != "succeeded"
    groups = {}
    for o in s.orchestrators:
        if o.validator == "colluding":
            groups.setdefault(o.validator_group, []).append(o.name)
    # A validator whose node was down: its down rounds, and the round its
    # opt-in was due and made in, when it was made later than due.
    down = {}
    for o in s.orchestrators:
        if o.validator and any(f.node == o.name for f in s.faults):
            made = [a["round"] for a in acts if a["act"] == "opt-in" and a["who"] == o.name]
            due = strategies.opt_in_round(o)
            down[o.name] = {"rounds": [r for r in range(1, s.rounds + 1) if s.down(o.name, r)],
                            "opt_in_due": due, "opt_in_made": made[0] if made and made[0] != due else None}
    return {"kinds": kinds, "late_rounds": {o.name: o.late_rounds for o in s.orchestrators if o.validator == "late"},
            "down": down,
            "groups": [groups[g] for g in sorted(groups)],
            "holders_hold": all(d.strategy == "hold" for d in s.delegators),
            "failing": {o.name: o.fail_millionths for o in s.orchestrators if o.fail_millionths},
            "by_round": by_round, "served": served,
            "paid": {n: {k: str(v) if k.endswith("_wei") else v for k, v in x.items()} for n, x in paid.items()},
            "pay_wei": {v: str(sum(int(x["pay_wei"].get(v, 0)) for x in by_round)) for v in kinds},
            "treasury_wei": str(sum(int(x["treasury_wei"]) for x in by_round))}


def check_mints(per: list[dict], rounds: list[dict], acts: list[dict], in_force=None, *, rules: str | None) -> list[str]:
    """Each claim's mint against the calculator's pay for its earning round at
    the score it read (its eligible reward at 10^6, and for a claim with no
    score, of a record from before scores), and each round's minted on the chain
    against its claims. A claim that differs, or names a round the record has
    no line for, is an observation the page shows as such: its earning
    round's node is marked unchecked and the round flagged. What differs, in words."""
    rows = {r["chain_round"]: r for r in per}
    found = []
    for a in acts:
        if a["act"] != "claim" or a["outcome"] != "succeeded":
            continue
        row = rows.get(a["earned_round"])
        if row is None:
            found.append(f"{a['node']}'s claim of chain round {a['earned_round']} minted {lpt(a['minted_wei'])} LPT, for a"
                         " round the record has no line for")
            continue
        node = row["nodes"][a["node"]]
        want, score = node["eligible_wei"], a.get("score", figures.SCORE)
        if score != figures.SCORE:
            want = str(figures.paid_at(a["earned_round"], {n: x["fees"] for n, x in row["nodes"].items()},
                                       {n: int(x["stake_wei"]) for n, x in row["nodes"].items()}, a["node"], score,
                                       in_force(row["round"]) if in_force else None, rules=rules))
        if a["minted_wei"] != want:
            node["mint_checked"] = False
            said = (f"{a['node']}'s claim of chain round {a['earned_round']} minted {a['minted_wei']} wei, the calculator's"
                    f" pay at score {score:,} is {want}")
            row["differs"].append(said)
            found.append(said)
    for line in rounds:
        claimed: dict[str, int] = {}
        for a in acts:
            if a["round"] == line["round"] and a["act"] == "claim" and a["outcome"] == "succeeded":
                claimed[a["node"]] = claimed.get(a["node"], 0) + int(a["minted_wei"])
        for n, o in line["orchestrators"].items():
            if "minted_wei" in o and int(o["minted_wei"]) != claimed.get(n, 0):
                said = (f"the chain minted {o['minted_wei']} wei for {n}'s claims in chain round {line['chain_round']},"
                        f" its claims {claimed.get(n, 0)}")
                rows[line["chain_round"]]["differs"].append(said)
                found.append(said)
                # The chain and the claims disagree: none of the node's claims run in this round is checked.
                for a in acts:
                    if (a["round"] == line["round"] and a["act"] == "claim" and a["outcome"] == "succeeded"
                            and a["node"] == n and a["earned_round"] in rows):
                        earned = rows[a["earned_round"]]
                        earned["nodes"][n]["mint_checked"] = False
                        earned["differs"].append(f"{n}'s claim of chain round {a['earned_round']} is not checked: {said}")
    return found


def buyback(s, run: dict, acts: list[dict], rounds: list[dict], network: int) -> dict:
    """The run's buy and burn after the drain as the chain showed it: each
    buy's Bought figures and the network's USDC the Broker held before and
    after, with the stand-in price; and what reconciliation against the
    calculator's buyback case found, or None (record.buyback_differs); or
    that none ran."""
    b = run.get("buyback")
    if not b or s is None:
        return {"ran": False, "network_micro_usdc": network}
    buys = [{"chain_round": x["chain_round"], "refused": (x["refused"] or {}).get("code"),
             **{k: (x["bought"] or {}).get(k) for k in record.BOUGHT}} for x in b["steps"] if x["action"] == "buy"]
    done = [x for x in buys if x["usdc_in_micro_usdc"] is not None]
    # Where what was bought and not burned went (R-28): a buy at a burn below the whole.
    credited = {k: str(sum(int((x.get("credited") or {}).get(k, 0)) for x in b["steps"])) for k in record.CREDITED}
    # Under a candidate that bonds, each buy's LPT bonded to each node, in the record's order.
    bonded = [{"chain_round": x["chain_round"], "round": x.get("round"), "bonded_wei": x["credited"][record.BONDED]}
              for x in b["steps"] if record.BONDED in (x.get("credited") or {})]
    found = record.buyback_differs(s, run, rounds, acts)
    return {"ran": True, "network_micro_usdc": network, "held_before_micro_usdc": b["held_before_micro_usdc"],
            "pool_usdc_micro_usdc": b["pool_usdc_micro_usdc"], "pool_lpt_wei": b["pool_lpt_wei"],
            "price": record.price(b["pool_usdc_micro_usdc"], int(b["pool_lpt_wei"]) // LPT),
            "split_millionths": b["split_millionths"], "buys": buys,
            "usdc_in_micro_usdc": sum(x["usdc_in_micro_usdc"] for x in done),
            "lpt_out_wei": str(sum(int(x["lpt_out_wei"]) for x in done)),
            "burned_wei": str(sum(int(x["burned_wei"]) for x in done)),
            **({"credited": credited} if any(int(v) for v in credited.values()) else {}),
            **({"bonded": bonded} if run.get("candidate") is not None else {}),
            "held_after_micro_usdc": b["held_after_micro_usdc"],
            "check": None if found is None else {"code": found[0], "detail": found[1]}}


# A refused buy's reason in plain words, by R-16's code.
REFUSAL_SAID = {
    "SLIPPAGE": "no purchase could be made within the price bound; the USDC stays held for a later buy",
    "NOTHING_HELD": "the network held no USDC to spend",
    "TWAP_NOT_READY": "the pool's price average did not yet cover a full interval",
    "ALREADY_BOUGHT": "a buy had already run in this round",
    "NOT_DUE": "a buy was not yet due on the deployment's schedule",
    "NO_LIQUIDITY": "the pool had no liquidity",
}


def trade_moves(b: dict, acts: list[dict], rounds: list[dict]) -> list[dict]:
    """For each file round with trades, the spot price just before its first
    trade and just after its last, before that round's buy: the pool as the
    previous round's step left it (the seed's, in round 1), moved by what
    each trade sent and received."""
    after = {line["round"]: line["market"] for line in rounds}
    out = []
    for r in sorted({a["round"] for a in record.trades_of(acts) if a["outcome"] == "succeeded"}):
        m = after.get(r - 1)
        usdc_, lpt_ = (m["usdc_micro_usdc"], int(m["lpt_wei"])) if m else (b["pool_usdc_micro_usdc"], int(b["pool_lpt_wei"]))
        start = record.spot(usdc_, lpt_)
        for a in record.trades_of(acts):
            if a["round"] == r and a["outcome"] == "succeeded":
                usdc_ += a.get("usdc_micro_usdc", 0) - a.get("usdc_out_micro_usdc", 0)
                lpt_ += int(a.get("lpt_wei", 0)) - int(a.get("lpt_out_wei", 0))
        out.append({"round": r, "from_micro_usdc": start, "to_micro_usdc": record.spot(usdc_, lpt_)})
    return out


def market(s, run: dict, acts: list[dict], rounds: list[dict], per: list[dict], network: int) -> dict | None:
    """With buys on schedule, each round's market as the record holds it,
    beside the LPT its claims minted: the pool's spot after the step, the
    TWAP the buy used, what it spent, bought and burned, or its refusal, and
    what stayed held; the seed's price, and the price each round's trades
    moved from and to before its buy; the totals spent and burned against
    the network's share."""
    if s is None or not s.on_schedule or not run.get("buyback") or not all("market" in x for x in rounds):
        return None
    b = run["buyback"]
    rows = []
    for line, row in zip(rounds, per):
        m = line["market"]
        buy = m["buy"] or {}
        rows.append({"round": line["round"], "chain_round": line["chain_round"], "drain": row["drain"],
                     "spot_micro_usdc": m["spot_micro_usdc"], "twap_x112": buy.get("twap_x112"),
                     "usdc_in_micro_usdc": buy.get("usdc_in_micro_usdc", 0), "lpt_out_wei": buy.get("lpt_out_wei", "0"),
                     "burned_wei": buy.get("burned_wei", "0"), "refused": m["refused"], "poke_refused": m["poke_refused"],
                     "held_micro_usdc": m["held_micro_usdc"], "minted_wei": row["minted_wei"]})
    extra = next(x for x in reversed(b["steps"]) if x["action"] == "buy")
    seed = record.spot(b["pool_usdc_micro_usdc"], int(b["pool_lpt_wei"]))
    return {"rows": rows, "seed_spot_micro_usdc": seed, "trade_moves": trade_moves(b, acts, rounds),
            "after_last": {"chain_round": extra["chain_round"], "refused": extra["refused"],
                           "usdc_in_micro_usdc": (extra["bought"] or {}).get("usdc_in_micro_usdc", 0),
                           "burned_wei": (extra["bought"] or {}).get("burned_wei", "0")},
            "network_micro_usdc": network,
            "spent_micro_usdc": sum(r["usdc_in_micro_usdc"] for r in rows) + ((extra["bought"] or {}).get("usdc_in_micro_usdc", 0)),
            "burned_wei": str(sum(int(r["burned_wei"]) for r in rows) + int((extra["bought"] or {}).get("burned_wei", 0))),
            "minted_wei": str(sum(int(r["minted_wei"]) for r in rows)),
            "held_after_micro_usdc": b["held_after_micro_usdc"]}


def changes(s, run: dict, rounds: list[dict]) -> list[dict]:
    """Each value [[announcements]] changed: the file round it was announced
    in and the one it counts from, the value before and after, and for the
    node cut the network's share of the run's most common ticket face under
    each (the larger face on a tie), the calculator's (R-03), and how many
    faces the run's tickets had."""
    if s is None or not s.announcements:
        return []
    rulebook = scenario.rulebook_parameters()
    counts: dict[int, int] = {}
    for line in rounds:
        for o in line["orchestrators"].values():
            for g, k in record.tickets_of(o).items():
                counts[g] = counts.get(g, 0) + k
    ticket = max(counts, key=lambda g: (counts[g], g)) if counts else None
    out = []
    for a in s.announcements:
        before_values = {**rulebook, **s.in_force(a.round)}
        for name, value in a.named:
            x = {"name": name, "group": a.group, "announced_round": a.round, "counts_from_round": a.counts_from_round,
                 "before": before_values[name], "after": value, "ticket_micro_usdc": None, "network_before": None,
                 "network_after": None}
            if name == "node_cut_millionths" and ticket:
                for key, r in (("network_before", a.round), ("network_after", a.counts_from_round)):
                    calc = figures.round_figures(1, {"n": ticket}, {"n": 0}, s.in_force(r), {"n": {ticket: 1}},
                                                 rules=s.candidate)
                    x[key] = ticket - calc["nodes"]["n"]["kept"]
                x["ticket_micro_usdc"] = ticket
                x["ticket_faces"] = len(counts)
            out.append(x)
    return out


def faults(s, run: dict, acts: list[dict], rounds: list[dict], per: list[dict]) -> list[dict]:
    """What each fault cost, from the record: for a down node, its fees in
    the rounds before and during it, where the jobs of its down rounds went
    and what they would have paid it at its own price had every one been
    routed to it (an upper bound: the routes might not have chosen it), the capped LPT of
    those rounds, and its cohort by state; for a stopped keeper, its round's
    length in blocks."""
    if s is None or not s.faults or not run.get("faults"):
        return []
    out = []
    for f, got in zip(s.faults, run["faults"]):
        x = {"service": f.service, "from_round": f.from_round, "stopped_block": got["stopped_block"],
             "started_block": got["started_block"]}
        if f.service == scenario.KEEPER_SERVICE:
            x.update(length_blocks=got["length_blocks"], late_blocks=got["late_blocks"], round_blocks=scenario.ROUND_BLOCKS)
            out.append(x)
            continue
        down = range(f.from_round, f.back_round)
        node = next(o for o in s.orchestrators if o.name == f.node)
        price = {o.capability: o.price_micro_usdc for o in node.offers}
        went: dict[str, dict] = {}
        own = 0
        for a in acts:
            if a["act"] == "job" and a["round"] in down and a["capability"] in price:
                to = a["to"] or "no node"
                mine = went.setdefault(to, {"jobs": 0, "booked_micro_usdc": 0})
                mine["jobs"] += 1
                mine["booked_micro_usdc"] += a["booked_micro_usdc"]
                own += price[a["capability"]]
        before = [r for r in per if r["round"] < f.from_round]
        cohort = {k: {"tickets": sum(1 for c in got["cohort"] if c["state"] == k),
                      "micro_usdc": sum(got["by_state"].get(k, {}).values())} for k in record.STATES}
        x.update(node=f.node, back_round=f.back_round, fees_before=sum(r["nodes"][f.node]["fees"] for r in before),
                 rounds_before=len(before), fees_during=sum(r["nodes"][f.node]["fees"] for r in per if r["round"] in down),
                 went=dict(sorted(went.items())), own_price_micro_usdc=own,
                 capped_wei=str(sum(int(r["capped_wei"]) for r in per if r["round"] in down)),
                 candidates=got["candidates"], dropped=len(got["dropped"]), cohort=cohort)
        out.append(x)
    return out


def fault_said(x: dict, fast: bool) -> str:
    """A fault and what it cost, in sentences."""
    if x["service"] == scenario.KEEPER_SERVICE:
        if fast:
            return (f"The keeper is stopped in round {x['from_round']}, which the fast model cannot show: it has no"
                    " blocks, and every rule counts rounds started (R-18), so a late round changes no figure.")
        return (f"The keeper was stopped in round {x['from_round']}, at block {x['stopped_block']}, and started again"
                f" at block {x['started_block']}: the round lasted {x['length_blocks']} blocks against"
                f" {x['round_blocks']}, {x['late_blocks']} late. No rule counts blocks within a round (R-18), so no"
                " round's figure moves by it.")
    rounds = (f"round {x['from_round']}" if x["back_round"] == x["from_round"] + 1 else
              f"rounds {x['from_round']} to {x['back_round'] - 1}")
    said = [f"{x['node']} was down in {rounds} and back in round {x['back_round']}" + (
        "." if fast else f": stopped at block {x['stopped_block']} and started again after block {x['started_block']}.")]
    said.append(f"Before it, {x['node']} settled {usdc(x['fees_before'])} USDC in {x['rounds_before']} round(s); in its"
                f" down rounds, {usdc(x['fees_during'])} USDC.")
    went = [f"{v['jobs']} to {n} ({usdc(v['booked_micro_usdc'])} USDC booked)" if n != "no node" else
            f"{v['jobs']} found no node offering it" for n, v in x["went"].items()]
    if went:
        jobs = sum(v["jobs"] for v in x["went"].values())
        said.append(f"Its offers were in no view, so the {jobs} job(s) of its capabilities in those rounds went elsewhere:"
                    f" {', '.join(went)}. Had every one of them been routed to {x['node']}, at its own price they would"
                    f" have paid it {usdc(x['own_price_micro_usdc'])} USDC: an upper bound, not fees it lost, since each"
                    " app's route chooses among the nodes in view and might not have chosen it.")
    said.append(f"The stake cap left {lpt(x['capped_wei'])} LPT of those rounds' reward unpaid.")
    if fast:
        said.append("The fast model settles every job in the round it was sent, so the node held no ticket when it stopped.")
    else:
        c = x["cohort"]
        parts = [f"{c[k]['tickets']} {k.replace('_', ' ').replace('settled down', 'settled while down')}"
                 f" ({usdc(c[k]['micro_usdc'])} USDC)" for k in record.STATES]
        said.append(f"When it stopped its database held {x['candidates']} unredeemed ticket(s)"
                    + (f", {x['dropped']} of them already settled and left out" if x["dropped"] else "")
                    + f": {', '.join(parts)}.")
    return " ".join(said)


def shade(per: list[dict], xs: list[float], bw: float, top: float, bottom: float, faults: list[dict]) -> str:
    """Each fault's rounds shaded behind a chart, labelled."""
    out = []
    for x in faults:
        rounds = range(x["from_round"], x.get("back_round") or x["from_round"] + 1)
        idx = [i for i, row in enumerate(per) if row["round"] in rounds]
        if idx:
            label = f"{x['node']} down" if x["service"] == scenario.NODE_SERVICE else "keeper stopped"
            x0 = xs[idx[0]] - bw / 2
            out.append(f'<rect x="{x0:.1f}" y="{top}" width="{bw * len(idx):.1f}" height="{bottom - top:.1f}"'
                       f' fill-opacity="0.35" style="fill:{FAULT}"><title>{E(label)}</title></rect>'
                       f'<text x="{x0 + 3:.1f}" y="{bottom - 4:.1f}">{E(label)}</text>')
    return "".join(out)


def change_said(x: dict) -> str:
    """A change in a sentence, as the page gives it under the charts."""
    head = f"announced in round {x['announced_round']}, in force from round {x['counts_from_round']}: "
    if x["name"] == "node_cut_millionths":
        verb = "rose" if x["after"] > x["before"] else "fell"
        said = f"the node cut {verb} from {pct_whole(x['before'])} to {pct_whole(x['after'])}"
        if x["network_before"] is not None:
            moved = "fell" if x["network_after"] < x["network_before"] else "rose"
            each = ("a ticket" if x.get("ticket_faces", 1) == 1 else
                    f"for a {x['ticket_micro_usdc']:,} micro-USDC ticket, the most common of the run's"
                    f" {x['ticket_faces']} ticket faces")
            said += (f", so the network's share for the buyback {moved} from {x['network_before']:,} to"
                     f" {x['network_after']:,} micro-USDC {each}")
        return head + said
    return head + f"{x['name']} changed from {x['before']:,} to {x['after']:,}"


def pct_whole(ppm: int) -> str:
    """Millionths as a percent, with no decimals when it is whole."""
    return f"{ppm // 10000}%" if ppm % 10000 == 0 else f"{ppm / 10000:.2f}%"


def refusal_said(x: dict | None) -> str:
    if x is None:
        return ""
    args = f"({', '.join(x['args'])})" if x.get("args") else ""
    return f"{x['code']}{args}: {REFUSAL_SAID.get(x['code'], 'refused')}"


def twap_price(twap_x112: str) -> str:
    """A TWAP in micro-USDC per wei times 2^112 as USDC per LPT, to the millionth, rounded."""
    v = (2 * int(twap_x112) * 10**18 + 2**112) // (2 * 2**112)
    return f"{v // MILLION:,}.{v % MILLION:06d}"


def delegators(out: dict, s, run: dict, acts: list[dict], rounds: list[dict], claims: dict, refused) -> None:
    """Each operator's own LPT and each delegator's LPT reward and yield, and
    by strategy; or why not."""
    fee_share = any(a["act"] in ("set-fee-share", "withdraw-fees") for a in acts)
    out["delegators_usdc"] = ("Nodes shared fees with their holders in this run: the yields here are"
                              " of LPT, and leave out each holder's USDC fee parts." if fee_share
                              else "No node shared its fees with its holders in this run: at the rulebook's default fee"
                              " share a node keeps all of its half, so no delegator earned USDC.")
    if s is None:
        out["delegators_why"] = "the record's scenario file cannot be read today"
        return
    if not claims:
        out["delegators_why"] = (f"no node claimed in this run, so no LPT was minted for the nodes or their delegators;"
                                 f" the nodes' eligible reward, {lpt(out['run']['eligible_wei'])} LPT, was left unclaimed")
        return
    if refused is not None:
        out["delegators_why"] = "this record predates per-holder figures: today's reader refuses it"
        return
    if out["mint_differs"]:
        out["delegators_why"] = ("a claim's mint differs from the calculator's eligible reward, so no holder's part can be"
                                 f" checked: {out['mint_differs'][0]}")
        return
    got, why = holders_lpt(s, acts, rounds, record.credited_buys(run))
    if got is None:
        out["delegators_why"] = why
        return
    for o in s.orchestrators:
        out["run"]["nodes"][o.name]["own_lpt_wei"] = str(got[o.name])
    if not s.delegators:
        out["delegators_why"] = "the file has no delegators"
        return
    # Bonded stake is sampled at the start of each of the file's rounds the record holds, the drain left out.
    sampled = min(s.rounds, out["run"]["played_rounds"]) or 1
    by_round = record.by_round_of([a for a in acts if a["act"] in ("bond", "rebond", "unbond")])
    holders = []
    strategies_of = run.get("strategies", {})
    for d in s.delegators:
        bonded, held = d.lpt * LPT, 0
        for r in range(1, sampled + 1):
            held += bonded  # bonded at the round's start
            for a in by_round.get(r, []):
                if a["who"] == d.name and a["outcome"] == "succeeded":
                    if a["act"] in ("bond", "rebond"):
                        bonded += int(a["amount_wei"])
                    elif a["act"] == "unbond":
                        bonded -= int(a["amount_wei"])
        average = held // sampled
        holders.append({"name": d.name, "strategy": strategies_of.get(d.name, d.strategy), "average_bonded_wei": str(average),
                        "lpt_wei": str(got[d.name]),
                        "yield_ppm": got[d.name] * MILLION // average if average else None})
    by: dict[str, list[dict]] = {}
    for h in holders:
        by.setdefault(h["strategy"], []).append(h)
    summary = []
    for name, hs in by.items():
        ys = [h["yield_ppm"] for h in hs if h["yield_ppm"] is not None]
        ls = [int(h["lpt_wei"]) for h in hs]
        summary.append({"strategy": name, "count": len(hs), "lpt_mean_wei": str(sum(ls) // len(ls)),
                        "lpt_min_wei": str(min(ls)), "lpt_max_wei": str(max(ls)),
                        "yield_mean_ppm": sum(ys) // len(ys) if ys else None, "yield_min_ppm": min(ys) if ys else None,
                        "yield_max_ppm": max(ys) if ys else None})
    out["delegators"] = {"holders": holders, "by_strategy": summary, "sampled_rounds": sampled}


# --- formatting -------------------------------------------------------------------

def lpt(wei) -> str:
    """Whole LPT and three decimals, rounded down."""
    wei = int(wei)
    sign, wei = ("-", -wei) if wei < 0 else ("", wei)
    return f"{sign}{wei // LPT:,}.{wei % LPT // 10**15:03d}"


def usdc(micro: int) -> str:
    sign, micro = ("-", -micro) if micro < 0 else ("", micro)
    cents = f"{micro % MILLION:06d}".rstrip("0").ljust(2, "0")
    return f"{sign}{micro // MILLION:,}.{cents}"


def pct(ppm) -> str:
    """Millionths as a percent to one decimal, rounded down."""
    return "–" if ppm is None else f"{ppm // 10000}.{ppm % 10000 // 1000}%"


def share_said(ppm, why: str) -> str:
    """A share, or in words why it has none."""
    return why if ppm is None else pct(ppm)


def gap(slot: float) -> float:
    """The space between two bars: 2 to 4 units, never more than a fifth of the slot, so a bar is never narrower than nothing."""
    return min(4.0, slot / 5)


E = html.escape


# --- the page -----------------------------------------------------------------------

# The page follows the reader's system: dark unless it asks for light. Every colour is one of these
# custom properties, the charts' too, so the one palette serves both.
PALETTE = {
    "dark": "--bg:#161617;--text:#ededec;--muted:#a3a29e;--line:#363634;--rule:#282827;--head:#202020;--drain:#7d7c78;"
            "--ok-bg:rgba(64,191,134,.1);--ok:#40bf86;--bad-bg:rgba(240,97,109,.12);--bad:#f0616d;--link:#6aa6ff;"
            "--stake:#4a90e8;--fee:#f07a45;--reward:#5b5953;--minted:#2fbf88;--unminted:#2b6e57;--capped:#4a4946;"
            "--disputed:#8f3f3e;--mark:#9d85ff;--fault:#6b6860",
    "light": "--bg:#fcfcfb;--text:#0b0b0b;--muted:#52514e;--line:#e2e1dc;--rule:#eeeeee;--head:#f3f2ef;--drain:#7a7974;"
             "--ok-bg:#eef7f0;--ok:#008300;--bad-bg:#fdf0ee;--bad:#e34948;--link:#1f5fbf;"
             "--stake:#2a78d6;--fee:#eb6834;--reward:#c9c7bf;--minted:#1baf7a;--unminted:#a7dfc9;--capped:#b9b8b2;"
             "--disputed:#f2a7a6;--mark:#7a5af5;--fault:#c9c6bd",
}
STYLE = f"""
:root{{color-scheme:dark;{PALETTE["dark"]}}}
@media (prefers-color-scheme:light){{:root{{color-scheme:light;{PALETTE["light"]}}}}}
""" + """
body{font:15px/1.5 system-ui,sans-serif;color:var(--text);background:var(--bg);max-width:1100px;margin:2em auto;padding:0 1em}
h1{font-size:1.6em;margin-bottom:.2em}h2{margin-top:2em;border-bottom:1px solid var(--line)}h3{margin-bottom:.3em}
.sub{color:var(--muted)}.outcome{padding:.8em 1em;border-radius:6px;margin:1em 0;border-left:6px solid}
.ok{background:var(--ok-bg);border-color:var(--ok)}.outcome ul{margin:.5em 0 0;padding-left:1.2em}.outcome summary{cursor:pointer;margin-top:.4em;color:var(--muted)}.bad{background:var(--bad-bg);border-color:var(--bad)}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:12px;margin:1em 0}.tile{border:1px solid var(--line);border-radius:6px;padding:.6em .8em}
.tile{position:relative;padding-right:2em}.tile b{display:block;font-size:1.4em;line-height:1.25}.tile span{color:var(--muted);font-size:.9em}
.info{position:absolute;top:.6em;right:.6em;width:1.3em;height:1.3em;border:1px solid var(--muted);border-radius:50%;font:italic 600 12px/1.3em Georgia,serif;text-align:center;cursor:help}
.info .tip{display:none;position:absolute;right:-.6em;top:1.8em;z-index:10;width:20em;padding:.6em .8em;background:var(--head);color:var(--text);border:1px solid var(--line);border-radius:6px;font:400 13px/1.45 system-ui,sans-serif;text-align:left;box-shadow:0 6px 20px rgba(0,0,0,.35)}
.info:hover .tip,.info:focus .tip{display:block}
table{border-collapse:collapse;margin:.5em 0 1.5em;font-size:13px}th,td{padding:3px 8px;border-bottom:1px solid var(--rule);text-align:right}
th{background:var(--head);position:sticky;top:0}td:first-child,th:first-child{text-align:left}
tr.drain td{color:var(--drain)}tr.differs td{background:var(--bad-bg)}tr.median td{font-weight:600;border-bottom:2px solid var(--line)}.note{color:var(--muted);font-size:.92em}
.charts{display:flex;flex-wrap:wrap;gap:16px}.legend span{display:inline-block;margin-right:1em}
.sw{display:inline-block;width:14px;height:4px;vertical-align:middle;margin-right:4px}
svg text{font:11px system-ui,sans-serif;fill:var(--muted)}svg .grid{stroke:var(--line)}svg circle{stroke:var(--bg)}
.tbl{max-height:30em;max-width:100%;width:fit-content;overflow:auto;margin:.5em 0 1.5em;border:1px solid var(--line);border-radius:6px}
.tbl table{margin:0}a{color:var(--link)}a.open{font-weight:600;text-decoration:none}a.open:hover{text-decoration:underline}
.pop{display:none;position:fixed;inset:0;z-index:100;overflow:auto;padding:4vh 2vw}.pop:target{display:block}
.pop .shade{position:fixed;inset:0;background:rgba(0,0,0,.6)}.pop .close{float:right;color:var(--muted);text-decoration:none}
.pop .box{position:relative;width:fit-content;min-width:min(32em,100%);max-width:1100px;margin:0 auto;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:1em 1.5em;box-shadow:0 10px 40px rgba(0,0,0,.45)}
.pop .box h2{margin-top:0;border:0}.pop svg{max-width:100%;height:auto}
"""
STAKE, FEE, REWARD, MINTED, UNMINTED, CAPPED = "var(--stake)", "var(--fee)", "var(--reward)", "var(--minted)", "var(--unminted)", "var(--capped)"
DISPUTED = "var(--disputed)"  # a claimed entitlement whose mint the calculator does not agree with
DISPUTED_LABEL = "disputed: not checked"
SPOT, TWAP, BURNED, MARK = "var(--stake)", "var(--fee)", "var(--bad)", "var(--mark)"
FAULT = "var(--fault)"  # a fault's rounds, shaded


def line_chart(rows: list[dict], series: list[tuple[str, str, str]], label: str, unit, said) -> str:
    """Values by round as lines: each series (key, colour, name) of whole
    numbers, None where a round has none; `unit` scales a value to the axis
    and `said` writes it."""
    w, h, left, top, bottom = 520, 220, 70, 10, 30
    n = len(rows)
    xs = [left + (w - left - 10) * (i + 0.5) / n for i in range(n)]
    values = [unit(r[k]) for r in rows for k, _, _ in series if r[k] is not None]
    lo, hi = (min(values), max(values)) if values else (0, 1)
    lo, hi = (lo - 1, hi + 1) if lo == hi else (lo - (hi - lo) / 10, hi + (hi - lo) / 10)

    def y(v: float) -> float:
        return top + (h - top - bottom) * (1 - (v - lo) / (hi - lo))
    parts = [f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="{E(label)}">']
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        parts.append(f'<line x1="{left}" x2="{w - 10}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
                     f'<text x="{left - 4}" y="{y(v) + 4:.1f}" text-anchor="end">{v:,.3f}</text>')
    step = max(1, n // 10)
    for i, r in enumerate(rows):
        if i % step == 0 or i == n - 1:
            parts.append(f'<text x="{xs[i]:.1f}" y="{h - 12}" text-anchor="middle">{r["round"]}</text>')
    parts.append(f'<text x="{(w + left) / 2:.0f}" y="{h - 1}" text-anchor="middle">round</text>')
    for key, colour, name in series:
        pts = [(i, r[key]) for i, r in enumerate(rows) if r[key] is not None]
        if len(pts) > 1:
            parts.append('<polyline points="' + " ".join(f"{xs[i]:.1f},{y(unit(v)):.1f}" for i, v in pts)
                         + f'" fill="none" stroke-width="2" style="stroke:{colour}"/>')
        for i, v in pts:
            parts.append(f'<circle cx="{xs[i]:.1f}" cy="{y(unit(v)):.1f}" r="3" style="fill:{colour}">'
                         f'<title>round {rows[i]["round"]}: {name} {said(v)}</title></circle>')
    parts.append("</svg>")
    return "".join(parts)


def marks(per: list[dict], xs: list[float], top: float, bottom: float, changes: list[dict]) -> str:
    """A dashed line at each round a change counts from, labelled."""
    out = []
    for r in sorted({x["counts_from_round"] for x in changes}):
        i = next((i for i, row in enumerate(per) if row["round"] == r), None)
        if i is not None:
            out.append(f'<line x1="{xs[i]:.1f}" x2="{xs[i]:.1f}" y1="{top}" y2="{bottom:.1f}" style="stroke:{MARK}"'
                       f' stroke-dasharray="4 3"><title>round {r}: a change counts from here</title></line>'
                       f'<text x="{xs[i] + 3:.1f}" y="{top + 10}">change</text>')
    return "".join(out)


def share_chart(node: str, per: list[dict], changes: list[dict] | None = None, faults: list[dict] | None = None) -> str:
    """A node's stake share and fee share by round on one 0 to 100% axis,
    the reward share, the smaller of the two, shaded beneath."""
    w, h, left, top, bottom = 520, 220, 40, 10, 30
    n = len(per)
    xs = [left + (w - left - 10) * (i + 0.5) / n for i in range(n)]

    # The axis tops at the first of these at or above the node's largest share, so a node of many with a few
    # percent is not a flat line at the bottom.
    shares = [v for r in per for k in ("stake_share", "fee_share") if (v := r["nodes"][node][k]) is not None]
    most = next((x for x in (20000, 40000, 100000, 200000, 400000) if max(shares, default=0) <= x), MILLION)

    def y(ppm: int) -> float:
        return top + (h - top - bottom) * (1 - ppm / most)
    parts = [f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img"'
             f' aria-label="{E(node)}: stake share and fee share by round">']
    for p in (0, most // 4, most // 2, most * 3 // 4, most):
        parts.append(f'<line x1="{left}" x2="{w - 10}" y1="{y(p):.1f}" y2="{y(p):.1f}" class="grid"/>'
                     f'<text x="{left - 4}" y="{y(p) + 4:.1f}" text-anchor="end">{p / 10000:g}%</text>')
    step = max(1, n // 10)
    for i, r in enumerate(per):
        if i % step == 0 or i == n - 1:
            parts.append(f'<text x="{xs[i]:.1f}" y="{h - 12}" text-anchor="middle">{r["round"]}</text>')
    parts.append(f'<text x="{(w + left) / 2:.0f}" y="{h - 1}" text-anchor="middle">round</text>')
    bw = (w - left - 10) / n
    parts.append(shade(per, xs, bw, top, y(0), faults or []))
    for i, r in enumerate(per):
        x = r["nodes"][node]
        if x["reward_share"] is not None and x["reward_share"] > 0:
            parts.append(f'<rect x="{xs[i] - bw / 2 + gap(bw) / 2:.1f}" y="{y(x["reward_share"]):.1f}" width="{bw - gap(bw):.1f}"'
                         f' height="{y(0) - y(x["reward_share"]):.1f}" style="fill:{REWARD}"><title>round {r["round"]}:'
                         f' reward share {pct(x["reward_share"])}</title></rect>')
    for key, colour in (("stake_share", STAKE), ("fee_share", FEE)):
        run: list[str] = []
        segments = []
        for i, r in enumerate(per):
            v = r["nodes"][node][key]
            if v is None:
                if run:
                    segments.append(run)
                run = []
            else:
                run.append(f"{xs[i]:.1f},{y(v):.1f}")
        if run:
            segments.append(run)
        for seg in segments:
            parts.append(f'<polyline points="{" ".join(seg)}" fill="none" stroke-width="2" style="stroke:{colour}"/>')
        for i, r in enumerate(per):
            v = r["nodes"][node][key]
            if v is not None:
                label = "stake share" if key == "stake_share" else "fee share"
                parts.append(f'<circle cx="{xs[i]:.1f}" cy="{y(v):.1f}" r="3" style="fill:{colour}">'
                             f'<title>round {r["round"]}: {label} {pct(v)}</title></circle>')
    parts.append(marks(per, xs, top, y(0), changes or []))
    parts.append("</svg>")
    return "".join(parts)


def reward_chart(per: list[dict], changes: list[dict] | None = None, faults: list[dict] | None = None) -> str:
    """Each round's node emission as the calculator divides it: minted by
    claims, eligible and not minted, and capped by the stake rule."""
    w, h, left, top, bottom = 1040, 240, 70, 10, 30
    n = len(per)
    heights = [int(r["eligible_wei"]) + int(r["capped_wei"]) for r in per]
    most = max(heights) or 1
    bw = (w - left - 10) / n

    def y(wei: int) -> float:
        return top + (h - top - bottom) * (1 - wei / most)
    parts = [f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="eligible, minted and capped LPT by round">']
    for k in range(5):
        v = most * k // 4
        parts.append(f'<line x1="{left}" x2="{w - 10}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
                     f'<text x="{left - 4}" y="{y(v) + 4:.1f}" text-anchor="end">{lpt(v).split(".")[0]}</text>')
    step = max(1, n // 20)
    for i, r in enumerate(per):
        x0, width = left + i * bw + gap(bw) / 2, bw - gap(bw)
        minted, eligible, capped = int(r["minted_wei"]), int(r["eligible_wei"]), int(r["capped_wei"])
        unchecked = [n for n, x in r["nodes"].items() if not x["mint_checked"]]
        base = 0
        disputed = sum(int(r["nodes"][n]["eligible_wei"]) for n in unchecked)
        for value, colour, label in ((minted, MINTED, "minted for this round"),
                                     (disputed, DISPUTED, DISPUTED_LABEL),
                                     (eligible - minted - disputed, UNMINTED, "eligible, not minted"),
                                     (capped, CAPPED, "capped")):
            if value > 0:
                parts.append(f'<rect x="{x0:.1f}" y="{y(base + value):.1f}" width="{width:.1f}"'
                             f' height="{max(y(base) - y(base + value) - 2, 0.5):.1f}" style="fill:{colour}" rx="2">'
                             f'<title>round {r["round"]}: {label} {lpt(value)} LPT</title></rect>')
            base += value
        if unchecked:  # a claim of this round minted other than the calculator's eligible reward: not shown as minted
            parts.append(f'<rect x="{x0:.1f}" y="{y(base):.1f}" width="{width:.1f}" height="{y(0) - y(base):.1f}"'
                         f' fill="none" stroke="#e34948" stroke-width="2"><title>round {r["round"]}: the mint of'
                         f' {E(", ".join(unchecked))}\'s claim differs from the calculator\'s eligible reward; it is not'
                         " shown as minted</title></rect>")
        if i % step == 0 or i == n - 1:
            parts.append(f'<text x="{x0 + width / 2:.1f}" y="{h - 12}" text-anchor="middle">{r["round"]}</text>')
    parts.append(shade(per, [left + i * bw + bw / 2 for i in range(n)], bw, top, y(0), faults or []))
    parts.append(marks(per, [left + i * bw + bw / 2 for i in range(n)], top, y(0), changes or []))
    parts.append(f'<text x="{(w + left) / 2:.0f}" y="{h - 1}" text-anchor="middle">round (earning)</text>')
    parts.append(f'<text x="12" y="{h / 2:.0f}" transform="rotate(-90 12 {h / 2:.0f})" text-anchor="middle">LPT</text>')
    parts.append("</svg>")
    return "".join(parts)


class Raw(str):
    """A table cell that is markup already, such as a link, and is not escaped again."""


def table(head: list[str], rows: list[list], classes: list[str] | None = None) -> str:
    """A table in a box of its own: a long one scrolls inside it, under its header, and the page does not."""
    out = ['<div class="tbl"><table><tr>' + "".join(f"<th>{E(h)}</th>" for h in head) + "</tr>"]
    for i, row in enumerate(rows):
        cls = f' class="{classes[i]}"' if classes and classes[i] else ""
        out.append(f"<tr{cls}>" + "".join(f"<td>{c if isinstance(c, Raw) else E(str(c))}</td>" for c in row) + "</tr>")
    return "".join(out) + "</table></div>"


def opens(anchor: str, label: str) -> Raw:
    """A link that opens the details behind it, one of the page's pop-ups."""
    return Raw(f'<a class="open" href="#{anchor}">{E(label)}</a>')


def popup(anchor: str, back: str, title: str, inner: str) -> str:
    """Details shown over the page when a link to #anchor is followed, with no script: the CSS :target
    rule shows it, and closing it goes back to #back, the section the link was in."""
    return (f'<div class="pop" id="{anchor}" role="dialog" aria-label="{E(title)}"><a class="shade" href="#{back}"'
            f' aria-label="Close"></a><div class="box"><a class="close" href="#{back}">Close ×</a>'
            f"<h2>{E(title)}</h2>{inner}</div></div>")


def model(f: dict, text: str) -> str:
    """Text the record or the reader wrote for a live run, in a fast run's words: a fast run has no chain."""
    if f["way"] != "fast":
        return text
    for chain, fast in (("chain round", "model round"), ("the chain's", "the fast model's"), ("on the chain", "in the fast model"),
                        ("the chain", "the fast model"), ("chain", "fast model")):
        text = text.replace(chain, fast)
    return text


def round_word(f: dict) -> str:
    """What the page calls the count of rounds the run's world keeps beside the file's own."""
    return "model round" if f["way"] == "fast" else "chain round"


def rounds_said(k: str) -> str:
    return f"{k} round" + ("" if k == "1" else "s")


def stand_in_said(x: str) -> str:
    """A stand-in the record lists, in plain words, its field name once in brackets after them."""
    m = CHANGED.match(x)
    if m:
        what, value = (WAITS[m[1]], rounds_said(m[2])) if m[1] in WAITS else ("A parameter the file changes", m[2])
        return f"{what[0].upper()}{what[1:]} is {value}, not the rulebook's {m[3]} ({m[1]})"
    m = NAMED.match(x)
    if m:
        return f"{m[2][0].upper()}{m[2][1:]} ({m[1]})"
    return x


def reason_said(text: str) -> str:
    """The older-format reader's reason, in plain words: what the record lacks, or holds beyond, what the reader
    expects, each key once."""
    m = KEYS.match(text)
    if not m:
        return text
    got, want = ast.literal_eval(m[2]), ast.literal_eval(m[3])
    parts = []
    if [k for k in want if k not in got]:
        parts.append("lacks fields the reader expects (" + ", ".join(k for k in want if k not in got) + ")")
    if [k for k in got if k not in want]:
        parts.append("has fields the reader does not expect (" + ", ".join(k for k in got if k not in want) + ")")
    return f"{m[1]} " + " and ".join(parts or ["has its fields in another order than the reader expects"])


def nodes_said(k: int) -> str:
    return f"{k} node" + ("" if k == 1 else "s")


def last_half(f: dict) -> list[dict]:
    """The last half of the file's rounds the record holds, the drain left out: the rounds the page's shares are read over."""
    played = [r for r in f["per_round"] if not r["drain"]] or f["per_round"]
    return played[len(played) // 2:]


def mean_share(rows: list[dict], n: str, key: str):
    """A node's mean share over these rounds, in millionths, floored; rounds where it has none left out."""
    got = [r["nodes"][n][key] for r in rows if r["nodes"][n][key] is not None]
    return sum(got) // len(got) if got else None


def claims_made(per: list[dict]) -> str:
    """The claims the nodes made of the record's rounds, as words ("2 claims"), or "" when they made none."""
    n = sum(1 for r in per for x in r["nodes"].values() if x["claimed"])
    return f"{n} claim{'s' if n != 1 else ''}" if n else ""


def summary(f: dict) -> list[str]:
    """What the run showed, in plain sentences: fees, stake against fees, reward, and the stand-ins that matter."""
    t, per, nodes = f["run"], f["per_round"], f["nodes"]
    out = [f"The apps paid {usdc(t['fees'])} USDC in fees: the nodes kept {usdc(t['kept'])} USDC and the network's share,"
           f" {usdc(t['network'])} USDC, is allocated for the buyback."
           + (" Each app's jobs and payments are in the Apps table below." if f["apps"] else "")]
    half = last_half(f)
    said = []
    for n in nodes:
        s, fs = mean_share(half, n, "stake_share"), mean_share(half, n, "fee_share")
        if s is None or fs is None:
            said.append(f"{n} has no share to compare")
            continue
        where = "near" if abs(s - fs) <= NEAR else ("above" if s > fs else "below")
        said.append(f"{n} held {pct(s)} of the stake against {pct(fs)} of the fees, {where} its fee share")
    if len(nodes) <= FEW:
        out.append(f"Over the last {len(half)} rounds before the drain, " + "; ".join(said) + ".")
    else:  # counted as the tile counts them: "near" is no measure when every node's share is a few points
        means = {n: (mean_share(half, n, "stake_share"), mean_share(half, n, "fee_share")) for n in nodes}
        above = sum(1 for s, fs in means.values() if s is not None and fs is not None and s > fs)
        none = sum(1 for s, fs in means.values() if s is None or fs is None)
        out.append(f"Over the last {len(half)} rounds before the drain, {above} of the {len(nodes)} nodes held a stake"
                   f" share above their fee share, so their fees limited their reward, and {len(nodes) - above - none}"
                   " held one at or below it" + (f"; {none} had no share to compare" if none else "")
                   + ". Each node's is in the Nodes table below.")
    unchecked = int(t["minted_unchecked_wei"])
    if int(t["minted_wei"]) or unchecked:
        minted = f"Claims minted {lpt(t['minted_wei'])} LPT of reward"
        if unchecked:
            minted += f", and claims that differ from the calculator minted {lpt(unchecked)} LPT more, not counted"
    elif claimed := claims_made(per):
        minted = f"The nodes' {claimed} minted no LPT, so none was minted for the nodes or their delegators"
    else:
        minted = "No node claimed, so no LPT was minted for the nodes or their delegators"
    out.append(f"{minted}. Another {lpt(t['unclaimed_wei'])} LPT was earned (eligible) but not claimed by the run's end."
               f" The reward rule left {lpt(t['capped_wei'])} LPT unpaid, the capped reward (capped_wei): {CAPPED_SAID}.")
    stand = []
    for x in f["stand_ins"]:
        m = CHANGED.match(x)
        if m and m[1] in WAITS:
            stand.append(f"{WAITS[m[1]]} is {rounds_said(m[2])}, not the rulebook's {m[3]}")
    if f["buyback"]["ran"]:
        stand.append(f"the buyback's price, {f['buyback']['price']} USDC per LPT, is invented by the file, not a market's")
    emitted = sum(int(r["eligible_wei"]) + int(r["capped_wei"]) for r in per) // len(per)
    stake = sum(int(x["stake_wei"]) for x in per[0]["nodes"].values())
    stand.append(f"the stake is test-scale: the rulebook's emission gives the nodes a ceiling of about"
                 f" {lpt(emitted).split('.')[0]} LPT a round on average, against a starting stake of"
                 f" {lpt(stake).split('.')[0]} LPT, so LPT amounts and yields are large and no forecast")
    out.append("Read it knowing these stand-ins: " + "; ".join(stand) + ".")
    return validators_said(f) + owners_said(f) + out


def owners_said(f: dict) -> list[str]:
    """Each owner's accounts together, in a sentence: what its apps paid, to
    its own nodes and to the network; what came back in USDC; its assumed
    cost; its LPT."""
    o = f.get("owners")
    if not o:
        return []
    if o["owners"] is None:
        return [f"The file ties accounts together by owner, but what they paid and received cannot be given: {o['why']}."]
    out = []
    for x in o["owners"]:
        said = f"{x['owner']} holds {names(x['accounts'])}."
        if x["usdc_paid"]:
            said += (f" Its apps paid {usdc(x['usdc_paid'])} USDC in fees, {usdc(x['usdc_to_own_nodes'])} of it to its own"
                     f" nodes and {usdc(x['usdc_network'])} of it to the network for the buyback.")
        said += (f" It received {usdc(x['usdc_kept'])} USDC of fees kept by its nodes and {usdc(x['usdc_fee_parts'])} in"
                 f" fee parts, against an assumed cost of {usdc(x['cost'])}: {usdc(x['usdc_net'])} USDC net."
                 f" It received {lpt(x['lpt_wei'])} LPT in reward cuts and holders' parts"
                 + (", validator pay included" if f["validators"] else "")
                 + (", and its nodes' bought bonds." if f.get("candidate") else "."))
        out.append(said)
    return out


def owners_section(f: dict) -> list[str]:
    """The owners' table: one row per owner, USDC and LPT kept apart."""
    o = f.get("owners")
    if not o or o["owners"] is None:
        return []
    rows = [[x["owner"], names(x["accounts"]), usdc(x["usdc_paid"]), usdc(x["usdc_to_own_nodes"]), usdc(x["usdc_network"]),
             usdc(x["usdc_kept"]), usdc(x["usdc_fee_parts"]), usdc(x["cost"]), usdc(x["usdc_net"]), lpt(x["lpt_wei"])]
            for x in o["owners"]]
    return ["<h2>Owners</h2>",
            '<p class="note">An owner ties one actor\'s accounts together, as the file names them; no participant sees it.'
            " USDC and LPT are kept apart. Paid is what its apps settled; kept is what its nodes' payouts received of their"
            " half after their fee share; fee parts are its holders' USDC shares of nodes' fees; cost is the file's"
            " assumed cost of the work. LPT is reward cuts and holders' parts of node rewards and validator pay, as though"
            " withdrawn when the run ends, from the calculator's ledger replaying the record"
            + (", and the LPT the candidate's buys bonded to its nodes, held by each node's own address" if f.get("candidate")
               else "") + ".</p>",
            table(["Owner", "Accounts", "Paid, USDC", "To its own nodes", "To the network", "Kept", "Fee parts", "Cost",
                   "Net USDC", "LPT"], rows)]


def names(xs) -> str:
    xs = list(xs)
    return ", ".join(xs[:-1]) + (" and " if len(xs) > 1 else "") + (xs[-1] if xs else "")


KIND_SAID = {"honest": "voted, for each node, the share of the jobs the apps sent it in the last round that succeeded",
             "absent": "never voted, which counts as 100% (R-11)"}


def validators_said(f: dict) -> list[str]:
    """The validator role in plain sentences: which node served badly and how
    its score moved; what each kind of validator voted and what the median
    did with it; and each node's reward against what 100% would have paid."""
    v = f["validators"]
    if v is None:
        return []
    out = []
    rounds = [x for x in v["by_round"] if not x["drain"]]
    for n in v["failing"]:
        sv = v["served"][n]
        moved = ", ".join(pct(x["scores"][n]) for x in rounds)
        out.append(f"{n} failed {sv['failed']} of the {sv['sent']} jobs the apps sent it"
                   f" ({pct(record.share(sv['failed'], sv['sent']))}). Its score, the median of the validators' votes,"
                   f" was by round {moved}.")
    kinds = v["kinds"]
    said = []
    for kind in ("honest", "absent", "late", "colluding"):
        who = [n for n, k in kinds.items() if k == kind]
        if not who:
            continue
        if kind == "late":
            for n in who:
                said.append(f"{n} (late) voted what an honest validator would have voted {rounds_said(str(v['late_rounds'][n]))}"
                            " earlier")
        elif kind == "colluding":
            for g in v["groups"]:
                said.append(f"{names(g)} (colluding) voted 100% for {'themselves' if len(g) > 1 else 'itself'} and 0% for"
                            " every other node")
        else:
            said.append(f"{names(who)} ({kind}) {KIND_SAID[kind]}")
    seated = max((len(x["members"]) for x in rounds), default=0)
    out.append(f"Of {len(kinds)} validators, {seated} were seated: " + "; ".join(said) + ".")
    for n, x in v.get("down", {}).items():
        late = (f" Its opt-in, due in round {x['opt_in_due']}, was made late, in round {x['opt_in_made']}, the round"
                " it was back." if x["opt_in_made"] is not None else "")
        out.append(f"{n}'s node was down in {rounds_said(str(len(x['rounds'])))} ({', '.join(map(str, x['rounds']))}),"
                   f" and as a validator it made no opt-in or vote while down; its standing votes stood.{late}")
    for g in v["groups"]:
        others = [n for n in f["nodes"] if n not in g]
        clean = [n for n in others if not v["served"][n]["failed"]]
        voted = rounds[1:]  # the first round's validators only opt in
        if not clean or not voted:
            continue
        # What was seen, not why: the group's seats and the seats in all, and the scores observed.
        mine = max(len(set(x["members"]) & set(g)) for x in voted)
        all_ = max(len(x["members"]) for x in voted)
        low = min(x["scores"][n] for x in voted for n in clean)
        high = max(x["scores"][n] for x in voted for n in clean)
        scored = pct(low) if low == high else f"{pct(low)} to {pct(high)}"
        out.append(f"The median: {names(g)} held {mine} of the {all_} seats, {'a' if 2 * mine > all_ else 'not a'}"
                   f" majority; every node outside their group that failed no job scored {scored} in rounds"
                   f" {voted[0]['round']} to {voted[-1]['round']}.")
    if any(x["claims"] for x in v["paid"].values()):
        each = "; ".join(f"{n} {lpt(x['at_score_wei'])} of {lpt(x['at_full_wei'])} LPT"
                         f" ({pct(record.share(int(x['at_score_wei']), int(x['at_full_wei'])))})"
                         for n, x in v["paid"].items() if x["claims"])
        exact = ("exact, since every holder holds and no stake moved with the rewards" if v["holders_hold"] else
                 "not exact: holders here move stake, which a different reward could have moved otherwise")
        out.append(f"What each node's claims were paid at the scores they read, against the same claims at 100%: {each}."
                   f" The comparison keeps each round's fees and stake as recorded, {exact}.")
    out.append(f"The validators were paid by their stake, whatever they voted (R-14): "
               + ", ".join(f"{n} {lpt(w)} LPT" for n, w in v["pay_wei"].items())
               + f"; the treasury received {lpt(v['treasury_wei'])} LPT (R-10).")
    return out


def validators_section(f: dict) -> list[str]:
    """Each node's score by round, and each validator's standing votes against the median."""
    v = f["validators"]
    nodes = f["nodes"]
    body = ["<h2>Validators and scores</h2>",
            '<p class="note">A node\'s score is the median of the seated validators\' standing votes on it as the'
            " round ends, a validator with no vote counting as 100% (R-11); a claim reads the score of the round it is"
            " made in, and pays that share of the node's reward. Every score here is the calculator's for the"
            " record's opt-ins and votes.</p>"]
    body.append(table(["round", "members", *nodes],
                      [[x["round"], len(x["members"]), *(pct(x["scores"][n]) for n in nodes)] for x in v["by_round"]],
                      ["drain" if x["drain"] else "" for x in v["by_round"]]))
    body.append("<h3>Each validator's votes against the median</h3>")
    body.append('<p class="note">A validator\'s standing vote on each node at the round\'s end; a dash is no vote,'
                " which counts as 100%.</p>")
    rows, classes = [], []
    for x in v["by_round"]:
        if x["drain"]:
            continue
        for who, kind in v["kinds"].items():
            rows.append([x["round"], f"{who} ({kind})", *(pct(x["votes"][who][n]) if n in x["votes"][who] else "–"
                                                         for n in nodes)])
            classes.append("")
        rows.append([x["round"], "median", *(pct(x["scores"][n]) for n in nodes)])
        classes.append("median")
    body.append(table(["round", "validator", *nodes], rows, classes))
    body.append("<h3>Reward at the score read, against 100%</h3>")
    body.append(table(["node", "jobs sent", "failed", "claims", "paid LPT", "at 100% LPT", "share"],
                      [[n, v["served"][n]["sent"], v["served"][n]["failed"], x["claims"], lpt(x["at_score_wei"]),
                        lpt(x["at_full_wei"]), pct(record.share(int(x["at_score_wei"]), int(x["at_full_wei"])))]
                       for n, x in v["paid"].items()]))
    body.append('<p class="note">At 100% is the calculator\'s pay for the same claims at a score of 10^6, with the same'
                " fees and stake. " + ("It is what the node would have been paid: every holder holds, so no stake"
                                       " depended on the rewards.</p>" if v["holders_hold"] else
                                       "It is not exactly what the node would have been paid: holders in this file move"
                                       " stake, and might have moved it otherwise.</p>"))
    return body


def outcome_block(f: dict) -> str:
    o = f["outcome"] or {"code": record.INCOMPLETE, "round": None, "detail": "run.json holds no outcome"}
    code = o["code"]
    where = f" at round {o['round']}" if o.get("round") is not None else ""
    if code == record.RECONCILED:
        said = "The run reported that it reconciled" if f["refused"] else "The run reconciled"
        lead = f"<b>{said}</b> ({E(code)}): {E(SAYS[code])}."
    else:
        lead = f"<b>The run did not reconcile</b> ({E(code)}{E(where)}): {E(SAYS.get(code, code))}."
    lines = [lead]
    if o.get("detail") and not (code == record.BOOKED_UNSETTLED and f["unsettled"]):
        lines.append(f"The run found: {E(model(f, o['detail']))}.")
    if code == record.BOOKED_UNSETTLED and f["unsettled"]:
        for u in f["unsettled"]:
            lines.append(f"{E(u['app'])} booked {usdc(u['micro_usdc'])} USDC ({u['micro_usdc']:,} micro-USDC) of jobs on"
                         f" {E(u['node'])} that never settled, so that amount is in no round's fees and no reward figure.")
        lines.append("The rule figures of every round are still the calculator's: the outcome is about money that never"
                     " moved, not about the reward rule.")
    elif code == record.SETTLED_OVER_BOOKED:
        lines.append(f"The rounds before{E(where)} match the calculator; from that round an app's own account no longer"
                     " explains what it paid.")
    elif code == record.CALCULATOR_DIFFERS:
        lines.append("The page shows the calculator's figures and marks each round where the record's own differs.")
    elif code == record.INCOMPLETE:
        lines.append(f"The page shows the {len(f['per_round'])} round(s) the record holds.")
    again = f["reconciled_again"]
    if again is not None and again["code"] != code:
        lines.append(f"Checked again today, the record gives {E(again['code'])}: {E(model(f, again['detail']))}.")
    cls = "ok" if code == record.RECONCILED else "bad"
    if f["refused"]:
        predates = (" It does not hold " + "; ".join(E(model(f, x)) for x in f["lacks"]) + ".") if f["lacks"] else ""
        lines.append(f'<span class="note">This record is in an older format that today\'s reader does not take, so its'
                     f" outcome is the one the run wrote, not checked again.{predates} The reader's reason:"
                     f" {E(model(f, reason_said(f['refused'])))}.</span>")
    said = summary(f) if f["per_round"] else []
    items = "".join(f"<li>{E(x)}</li>" for x in said)
    return (f'<div class="outcome {cls}">' + "<br>".join(lines)
            + (f"<details><summary>What the run showed, in {len(said)} points</summary><ul>{items}</ul></details>"
               if items else "") + "</div>")


def headline(f: dict) -> str:
    t, per, nodes = f["run"], f["per_round"], f["nodes"]
    half = last_half(f)

    def balance(rows):
        e = sum(int(r["eligible_wei"]) for r in rows)
        return record.share(e, e + sum(int(r["capped_wei"]) for r in rows))
    end = ([r for r in per if not r["drain"]] or per)[-1]  # the file's last round the record holds: the drain is no measure
    # Each tile is (figure, a few words, the whole of what it means): the words show, the rest behind its "i".
    unchecked = int(t["minted_unchecked_wei"])
    if unchecked:
        minted = (f"{lpt(t['minted_wei'])} LPT", "minted by claims", f"minted: created by claims the calculator agrees"
                  f" with, of {lpt(t['eligible_wei'])} LPT earned (eligible); {lpt(unchecked)} LPT more from claims that"
                  f" differ, not counted; {lpt(t['unclaimed_wei'])} LPT earned and not claimed by the run's end; {unpaid(t)}")
    elif int(t["minted_wei"]):
        minted = (f"{lpt(t['minted_wei'])} LPT", "minted by claims", f"minted: created by claims, of"
                  f" {lpt(t['eligible_wei'])} LPT earned (eligible); {lpt(t['unclaimed_wei'])} LPT earned and not claimed"
                  f" by the run's end; {unpaid(t)}")
    else:
        claimed = claims_made(per)
        made = f"the nodes' {claimed} minted none" if claimed else "no node claimed, so none was minted"
        minted = ("no LPT minted by claims", f"the nodes' {claimed} minted none" if claimed else "no node claimed",
                  f"{made} for the nodes or their delegators; {lpt(t['eligible_wei'])} LPT was earned (eligible);"
                  f" {unpaid(t)}")
    tiles = [
        (f"{usdc(t['fees'])} USDC", "fees paid",
         f"fees paid; the network's share, allocated for the buyback, {usdc(t['network'])} USDC"),
        (pct(balance(per)), "of the offered reward earned",
         f"of the reward the rules offered the nodes, earned (eligible) over all {len(per)} rounds ({pct(balance(half))}"
         f" over the last {len(half)} before the drain); the rest is capped: {CAPPED_SAID}"),
        minted,
    ]
    if len(nodes) <= FEW:
        tiles.append((", ".join(f"{n} {pct(mean_share(half, n, 'stake_share'))} against"
                                f" {pct(mean_share(half, n, 'fee_share'))}" for n in nodes),
                      "stake share against fee share",
                      f"stake share against fee share, mean over the last {len(half)} rounds before the drain; in round"
                      f" {end['round']}, the file's last it holds: "
                      + ", ".join(f"{n} {pct(end['nodes'][n]['stake_share'])} against {pct(end['nodes'][n]['fee_share'])}"
                                  for n in nodes)))
    else:
        means = {n: (mean_share(half, n, "stake_share"), mean_share(half, n, "fee_share")) for n in nodes}
        limited = sum(1 for s, fs in means.values() if s is not None and fs is not None and s > fs)
        tiles.append((f"{limited} of {len(nodes)} nodes", "had their reward limited by their fees",
                      f"held a stake share above their fee share, mean over the last {len(half)} rounds before the drain,"
                      " so their fees limited their reward (R-08)"))
    b = f["buyback"]
    if b["ran"] and int(b["burned_wei"]):
        where = "in the calculator" if f["way"] == "fast" else "on the chain"
        tiles.append((f"{lpt(b['burned_wei'])} LPT", f"burned {where}" + (", not reconciled" if b["check"] else ""),
                      f"{lpt(b['burned_wei'])} LPT burned {where}, against {lpt(t['minted_wei'])} LPT minted, bought with"
                      f" {usdc(b['usdc_in_micro_usdc'])} USDC at the invented price of {b['price']} USDC per LPT"
                      + ("; it does not reconcile with the calculator" if b["check"] else "")))
    if f["delegators"]:
        tiles.append((", ".join(f"{x['strategy']} {pct(x['yield_mean_ppm'])}" for x in f["delegators"]["by_strategy"]),
                      "delegators' mean yield", "delegators' mean yield by strategy over the run, not a yearly rate"))
    if len(nodes) <= FEW:
        tiles.append((", ".join(f"{n} {usdc(t['nodes'][n]['profit'])}" for n in nodes), "operators' profit, USDC",
                      "operators' profit in USDC: fees kept less the file's assumed cost"))
    else:
        profit = {n: t["nodes"][n]["profit"] for n in nodes}
        low, high = min(profit, key=profit.get), max(profit, key=profit.get)
        tiles.append((f"{usdc(sum(profit.values()))} USDC", "operators' profit",
                      f"operators' profit, all {len(nodes)} nodes: fees kept less the file's assumed cost; from"
                      f" {usdc(profit[low])} ({low}) to {usdc(profit[high])} ({high})"))
    return '<div class="tiles">' + "".join(
        f'<div class="tile"><b>{E(a)}</b><span>{E(b)}</span><span class="info" tabindex="0">i<span class="tip"'
        f' role="tooltip">{E(c)}</span></span></div>' for a, b, c in tiles) + "</div>"


def render(f: dict) -> str:
    title = f"{f['name']}: {f['way']} run"
    fast = f["way"] == "fast"
    cr = round_word(f)
    if fast:
        sub = (f"{f['rounds']} rounds in the fast model; {nodes_said(len(f['nodes']))}. The fast model settles every job in"
               " the round it was sent, with no latency or gas. It counts its own rounds beside the file's, from"
               f" {f['first_chain_round']} (model round).")
    else:
        sub = f"{f['rounds']} rounds from chain round {f['first_chain_round']}; {nodes_said(len(f['nodes']))}."
    body = ([f'<p class="candidate"><b>{E(scenario.candidate_said(f["candidate"]))}.</b> This run was made under a rule'
             " set the rulebook does not hold, a candidate: its figures are the calculator's alone.</p>"]
            if f.get("candidate") is not None else [])
    body += [f"<h1>{E(title)}</h1>", f'<p class="sub">{E(sub)}</p>', outcome_block(f)]
    if f["warnings"]:
        body.append('<div class="warnings"><h2>Warnings the run gave before round 1</h2><ul>'
                    + "".join(f"<li><b>{E(w['code'])}</b>, {E(w['name'])}: {E(w['detail'])}</li>" for w in f["warnings"])
                    + "</ul><p class=\"note\">A warning does not change the outcome.</p></div>")
    if not f["per_round"]:
        body.append("<p>The record has no round lines, so there are no figures to show.</p>")
        return page(title, body, f)
    t, per, nodes = f["run"], f["per_round"], f["nodes"]
    body.append(headline(f))
    body += owners_section(f)
    body.append("<h2>Reward: eligible, minted and capped</h2>")
    body.append('<p class="note">Each bar is one round\'s reward for the nodes, as the calculator divides it: minted by'
                f" claims for that round, eligible and not yet minted, and capped: {CAPPED_SAID}. A red outline marks a round whose claim minted other"
                " than the calculator's figure; that mint is not counted.</p>")
    body.append(f'<p class="legend"><span><i class="sw" style="background:{MINTED};height:10px"></i>minted for the round</span>'
                f'<span><i class="sw" style="background:{UNMINTED};height:10px"></i>eligible, not minted</span>'
                + (f'<span><i class="sw" style="background:{DISPUTED};height:10px"></i>{DISPUTED_LABEL}: claimed, its mint'
                   " not the calculator's</span>" if f["mint_differs"] else "")
                + f'<span><i class="sw" style="background:{CAPPED};height:10px"></i>capped</span></p>')
    body.append(reward_chart(per, f["changes"], f["faults"]))
    nm = f["never_minted"]
    if not nm["final_rounds"]:
        final = "so no round's amount is final yet"
    elif nm["final_rounds"] < len(per):
        final = f"so the amounts of {nm['final_rounds']} of its {len(per)} rounds are final"
    else:
        final = "so every round's amount is final"
    if nm.get("delays"):
        delays = [f"{x['delay']} from round {x['from_round']}" for x in nm["delays"]]
        after = (f"the reward delay in force in the round plus {nm['window']} rounds after it (the delay is "
                 f"{', '.join(delays[:-1])} and {delays[-1]})")
    else:
        after = f"{nm['delay']} + {nm['window']} rounds after it"
    body.append(f"<p>Over the run <b>{lpt(t['capped_wei'])} LPT</b> was capped: {CAPPED_SAID}. It is never minted."
                f" With what nobody claimed, {lpt(t['unclaimed_wei'])} LPT, it makes the never-minted amount (R-09). A"
                f" round's never-minted amount is final once its claim window closes, {after}: the first"
                f" round's closes at {cr} {nm['first_closes']}, and the run ended at {cr}"
                f" {nm['last_chain_round']}, {final}.</p>")
    if f["mint_differs"]:
        body.append(f'<p><b>A mint differs from the calculator.</b> {E("; ".join(model(f, x) for x in f["mint_differs"]))}.'
                    f" Those mints ({lpt(t['minted_unchecked_wei'])} LPT) are left out of every minted total, and no"
                    " holder's LPT is given.</p>")
    if f["changes"]:
        body.append("<h2>Parameter changes</h2>")
        body.append("<p>" + "</p><p>".join(E(change_said(x)[:1].upper() + change_said(x)[1:]) + "." for x in f["changes"]) + "</p>")
        body.append('<p class="note">A change is a mark at the round it counts from on the reward chart above and on each node\'s share chart.'
                    " The announcement waits R-25's seven rounds of notice; each round's figures are the calculator's under"
                    " the values in force in that round.</p>")
    if f["faults"]:
        body.append("<h2>Faults</h2>")
        body.append("<p>" + "</p><p>".join(E(fault_said(x, fast)) for x in f["faults"]) + "</p>")
        body.append('<p class="note">A fault\'s rounds are shaded on the reward chart above and on each node\'s share chart.</p>')
    if f["market"]:
        body.append(market_section(f))
    if f["validators"]:
        body += validators_section(f)
    body.append("<h2>Fees, the network's share and the buyback</h2>")
    body.append(f"<p>The apps' fees came to {usdc(t['fees'])} USDC: the nodes kept {usdc(t['kept'])} USDC and the"
                f" network's share, {usdc(t['network'])} USDC, is allocated for the buyback."
                + (" The buys during the run are shown above.</p>" if f["market"] else
                   buyback_section(f["buyback"], t, f) if f["buyback"]["ran"] else
                   " <b>No buyback ran in this run</b>, so nothing was bought or burned.</p>"))
    wide = len(nodes) > WIDE
    pops = []
    body.append('<h2 id="nodes">Nodes</h2>')
    body.append('<p class="note">One row a node, for the whole run. <b>Click a node</b> for its stake and fee shares by'
                " round as a chart, its figures by round" + (" and its offers" if wide and f["offers"] else "") + ". A"
                " node's reward share is the smaller of its fee share and its stake share (R-08). Its fee share here is"
                " its fees over all fees, and its stake share its stake summed over the rounds over all nodes' stake"
                " summed. Profit is fees kept less the file's assumed cost of the jobs, in USDC. LPT is not priced:"
                " minted is what the node's claims minted, shared with its holders; the operator's own is its cut and"
                " its own bond's part, the calculator's.</p>")
    rows = []
    for i, n in enumerate(nodes):
        x = t["nodes"][n]
        own = "not given" if x["own_lpt_wei"] is None and f["delegators_why"] else \
            ("–" if x["own_lpt_wei"] is None else lpt(x["own_lpt_wei"]))
        rows.append([opens(f"n{i + 1}", n), share_said(x["stake_share"], "no stake"), share_said(x["fee_share"], "no fees"),
                     usdc(x["fees"]), usdc(x["kept"]), usdc(x["cost"]), usdc(x["profit"]), lpt(x["eligible_wei"]),
                     lpt(x["minted_wei"]), own])
        pops.append(node_popup(f, i, n, wide))
    body.append(table(["node", "stake share", "fee share", "fees USDC", "kept USDC", "assumed cost USDC", "profit USDC",
                       "eligible LPT", "minted LPT", "operator's own LPT"], rows))
    if any(t["nodes"][n]["own_lpt_wei"] is None for n in nodes) and f["delegators_why"]:
        body.append(f'<p class="note">The operator\'s own LPT is not given: {E(model(f, f["delegators_why"]))}.</p>')
    if f["apps"]:
        body.append('<h2 id="apps">Apps</h2>')
        body.append('<p class="note">How each app reaches the network: Builder Core embedded, or the inference gateway,'
                    " each task its calls in turn, each carrying the answers before it, all to the node its route named"
                    " for the task. A gateway app's jobs are its calls; a call that did not succeed ended its task."
                    " <b>Click an app</b> for what it settled at each node.</p>")
        rows = []
        for i, x in enumerate(f["apps"]):
            rows.append([opens(f"a{i + 1}", x["name"]), "Builder Core embedded" if x["tasks"] is None else
                         f"the inference gateway: {x['tasks']} task(s) of {x['steps']} call(s)", x["route"], x["jobs"],
                         x["succeeded"], usdc(x["booked"]), usdc(sum(x["settled"].values())), len(x["settled"])])
            said = (f'<p class="sub">{E(rows[-1][1])}, routed {E(x["route"])}: {x["succeeded"]} of {x["jobs"]} jobs'
                    f" succeeded; booked {usdc(x['booked'])} USDC, settled {usdc(sum(x['settled'].values()))} USDC.</p>")
            pops.append(popup(f"a{i + 1}", "apps", x["name"], said + (
                table(["node", "settled USDC"], [[n, usdc(v)] for n, v in x["settled"].items()])
                if x["settled"] else "<p>It settled nothing at any node.</p>")))
        body.append(table(["app", "through", "route", "jobs", "succeeded", "booked USDC", "settled USDC", "nodes paid"],
                          rows))
    if f["offers"]:
        body.append("<h2>Offers, switches and jobs not served</h2>")
        rows = []
        for r in f["offers"]:
            rows.append(([] if wide else
                         ["down" if n in r.get("down", ()) else
                          ", ".join(f"{c} {usdc(p)}" for c, p in r["offers"].get(n, {}).items()) or "none" for n in nodes])
                        + ["; ".join(f"{x['node']}: {x['from']} to {x['to']}, {usdc(x['cost'])}" for x in r["switches"]),
                           "; ".join(f"{n}: " + ", ".join(f"{k} {v}" for k, v in sorted(codes.items()))
                                     for n, codes in sorted(r["refused"].items())),
                           "; ".join(f"{a} {v}" for a, v in r["unserved"].items())])
        if wide:
            body.append('<p class="note">Each switch, a node serving another capability, with its assumed cost, part of'
                        " the node's cost in that round; the jobs refused at each node, by the door's code; and each"
                        " app's jobs not served. Each node's offers by round are in its pop-up, from the Nodes table.</p>")
            if any(any(x) for x in rows):
                body.append(table(["round", "switches, cost USDC", "jobs refused", "unserved"],
                                  [[r["round"], *x] for r, x in zip(f["offers"], rows)]))
            else:
                body.append("<p>No node switched, no job was refused and every job was served, in every round.</p>")
        else:
            body.append('<p class="note">Each node\'s offers in force at the round\'s end, capability and price in USDC a'
                        " job (none: it has not entered, or has left; down: its node is stopped, so no app sees its"
                        " offers); each switch, serving another capability, with its assumed cost, part of the node's cost"
                        " in that round; the jobs refused at each node, by the door's code, and each app's jobs not"
                        " served.</p>")
            body.append(table(["round", *nodes, "switches, cost USDC", "jobs refused", "unserved"],
                              [[r["round"], *x] for r, x in zip(f["offers"], rows)]))
    body.append("<h2>Delegators</h2>")
    body.append('<p class="note">A delegator\'s yield is its LPT reward over the run divided by its average bonded'
                " stake: simulated LPT on simulated LPT, not a yearly rate. The reward is its part of every round its node"
                " claimed, withdrawn or not, from the calculator replaying the record. Bonded stake is taken at the start"
                " of each of the file's rounds, the drain left out.</p>")
    d = f["delegators"]
    if d is None:
        body.append(f"<p>No delegator figures: {E(model(f, f['delegators_why']))}.</p>")
    else:
        body.append(table(["strategy", "delegators", "mean yield", "min yield", "max yield", "mean LPT", "min LPT",
                           "max LPT"],
                          [[x["strategy"], x["count"], pct(x["yield_mean_ppm"]), pct(x["yield_min_ppm"]),
                            pct(x["yield_max_ppm"]), lpt(x["lpt_mean_wei"]), lpt(x["lpt_min_wei"]), lpt(x["lpt_max_wei"])]
                           for x in d["by_strategy"]]))
        body.append("<details><summary>Each delegator</summary>" + table(
            ["delegator", "strategy", "average bonded LPT", "LPT reward", "yield"],
            [[h["name"], h["strategy"], lpt(h["average_bonded_wei"]), lpt(h["lpt_wei"]), pct(h["yield_ppm"])]
             for h in d["holders"]]) + "</details>")
    if f["delegators_usdc"]:
        body.append(f"<p>{E(f['delegators_usdc'])}</p>")
    body.append("<h2>By round</h2>")
    body.append('<p class="note">' + ("" if fast else "Fees are those settled in the round's chain round. ")
                + "Minted is what claims minted for that round. Grey rows are the drain; a red row is one where the"
                " record's own figure differs from the calculator's, which is the one shown.</p>")
    rows, classes = [], []
    for r in per:
        rows.append([r["round"], r["chain_round"], usdc(r["fees"]), usdc(r["kept"]), usdc(r["network"]),
                     lpt(r["eligible_wei"]), lpt(r["minted_wei"]), lpt(r["capped_wei"]),
                     model(f, "; ".join(r["differs"])) or ("drain" if r["drain"] else "")])
        classes.append("differs" if r["differs"] else ("drain" if r["drain"] else ""))
    rows.append(["run", "", usdc(t["fees"]), usdc(t["kept"]), usdc(t["network"]), lpt(t["eligible_wei"]),
                 lpt(t["minted_wei"]), lpt(t["capped_wei"]), ""])
    classes.append("")
    body.append(table(["round", cr, "fees USDC", "kept USDC", "network's share USDC", "eligible LPT",
                       "minted LPT", "capped LPT", ""], rows, classes))
    body.append('<p class="note">USDC to the micro-USDC; LPT to three decimals, rounded down, with every figure exact'
                " in wei in the data block of this page; shares in percent to one decimal, rounded down.</p>")
    if f["stand_ins"]:
        body.append("<details><summary>Stand-ins this run lists</summary><ul>"
                    + "".join(f"<li>{E(stand_in_said(x))}</li>" for x in f["stand_ins"]) + "</ul></details>")
    return page(title, body + pops, f)


def node_popup(f: dict, i: int, n: str, wide: bool) -> str:
    """One node's details, behind its row in the Nodes table: its shares by round as a chart, its figures by
    round, and, when the offers table has no column for it, its offers by round."""
    t, per = f["run"], f["per_round"]
    x = t["nodes"][n]
    inner = [f'<p class="sub">Over the run: stake share {share_said(x["stake_share"], "no stake")}, fee share'
             f' {share_said(x["fee_share"], "no fees")}, fees {usdc(x["fees"])} USDC, profit {usdc(x["profit"])} USDC,'
             f" minted {lpt(x['minted_wei'])} LPT.</p>",
             "<h3>Stake share against fee share</h3>",
             '<p class="note">Its reward share is the smaller of the two (R-08): where its stake line is above its fee'
             " line, its fees limit its reward. Rounds after the file's last are the drain, with no jobs sent.</p>",
             f'<p class="legend"><span><i class="sw" style="background:{STAKE}"></i>stake share</span>'
             f'<span><i class="sw" style="background:{FEE}"></i>fee share</span>'
             f'<span><i class="sw" style="background:{REWARD};height:10px"></i>reward share, the smaller</span></p>',
             share_chart(n, per, f["changes"], f["faults"]),
             "<h3>By round</h3>"]
    rows, classes = [], []
    for r in per:
        y = r["nodes"][n]
        no_fees, no_stake = "no fees" if not r["fees"] else None, None
        if y["stake_share"] is None:
            no_stake = "no stake"
        rows.append([r["round"], lpt(y["stake_wei"]), share_said(y["stake_share"], "no stake"),
                     share_said(y["fee_share"], "no fees"), share_said(y["reward_share"], no_fees or no_stake or ""),
                     usdc(y["fees"]), usdc(y["kept"]), usdc(y["cost"]), usdc(y["profit"]), lpt(y["eligible_wei"]),
                     lpt(y["minted_wei"]) + ("" if y["mint_checked"] else " (differs from the calculator)")])
        classes.append("differs" if not y["mint_checked"] else ("drain" if r["drain"] else ""))
    inner.append(table(["round", "stake LPT", "stake share", "fee share", "reward share", "fees USDC", "kept USDC",
                        "assumed cost USDC", "profit USDC", "eligible LPT", "minted LPT"], rows, classes))
    inner.append('<p class="note">Grey rows are the drain. A share is "no fees" or "no stake" where its round\'s total'
                 " is zero. Minted counts only mints the calculator agrees with.</p>")
    if wide and f["offers"]:
        spans: list[list] = []
        for r in f["offers"]:
            said = "down" if n in r.get("down", ()) else \
                ", ".join(f"{c} {usdc(p)}" for c, p in r["offers"].get(n, {}).items()) or "none"
            if spans and spans[-1][2] == said:
                spans[-1][1] = r["round"]
            else:
                spans.append([r["round"], r["round"], said])
        inner.append("<h3>Offers</h3>")
        inner.append('<p class="note">Its offers in force at each round\'s end, capability and price in USDC a job (none:'
                     " it has not entered, or has left; down: its node is stopped, so no app sees its offers).</p>")
        inner.append(table(["rounds", "offers"], [[f"{a}" if a == b else f"{a}–{b}", said] for a, b, said in spans]))
    return popup(f"n{i + 1}", "nodes", n, "".join(inner))


def market_section(f: dict) -> str:
    """The buys on the deployment's schedule: price by round, burned against
    minted, the trader's move, what was spent and burned, each refusal in
    words, and a table by round."""
    m, b, fast = f["market"], f["buyback"], f["way"] == "fast"
    rows = m["rows"]
    out = ["<h2>The market and the buyback by round</h2>"]
    said = (f"The test pool was seeded at {usdc(m['seed_spot_micro_usdc'])} USDC per LPT, an invented price, and the"
            " Buyback bought on the deployment's schedule, once a round, "
            + ("in the calculator's buyback case at the fast model's times." if fast else "on the chain."))
    if m["trade_moves"]:
        moves = [f"in round {x['round']} from {usdc(x['from_micro_usdc'])} to {usdc(x['to_micro_usdc'])}"
                 for x in m["trade_moves"]]
        said += (" The trades in the pool moved the price "
                 + (", ".join(moves[:-1]) + " and " if len(moves) > 1 else "") + moves[-1]
                 + " USDC per LPT, each before that round's buy; the buys moved it too, and the chart gives the price"
                   " after each round's buy.")
    said += (f" The buys spent <b>{usdc(m['spent_micro_usdc'])} USDC</b> of the network's share of"
             f" {usdc(m['network_micro_usdc'])} USDC and burned <b>{lpt(m['burned_wei'])} LPT</b>, against"
             f" {lpt(m['minted_wei'])} LPT minted by claims; {usdc(m['held_after_micro_usdc'])} USDC was still held at"
             " the end." + credited_said(b))
    out.append(f"<p>{said}</p>")
    refused = [r for r in rows if r["refused"]]
    if refused:
        out.append("<ul>" + "".join(f"<li>Round {r['round']}: the buy was refused {E(refusal_said(r['refused']))}."
                                    + (f" The poke after it was refused {E(refusal_said(r['poke_refused']))}."
                                       if r["poke_refused"] else "") + "</li>" for r in refused) + "</ul>")
    last = m["after_last"]
    if last["refused"]:
        out.append(f'<p class="note">One more buy, in the round after the last, was refused'
                   f" {E(refusal_said(last['refused']))}.</p>")
    else:
        out.append(f'<p class="note">One more buy, in the round after the last, spent {usdc(last["usdc_in_micro_usdc"])} USDC'
                   f" and burned {lpt(last['burned_wei'])} LPT.</p>")
    price = lambda v: f"{usdc(v)} USDC per LPT"  # noqa: E731
    chart_rows = [{"round": r["round"], "spot": r["spot_micro_usdc"],
                   "twap": None if r["twap_x112"] is None else int(twap_price(r["twap_x112"]).replace(",", "").replace(".", "")),
                   "burned": int(r["burned_wei"]), "minted": int(r["minted_wei"])} for r in rows]
    out.append(f'<p class="legend"><span><i class="sw" style="background:{SPOT}"></i>spot after the round\'s step</span>'
               f'<span><i class="sw" style="background:{TWAP}"></i>TWAP the buy used</span>'
               f'<span><i class="sw" style="background:{BURNED}"></i>LPT burned</span>'
               f'<span><i class="sw" style="background:{MINTED}"></i>LPT minted</span></p>')
    out.append('<div class="charts"><div><h3>Price, USDC per LPT</h3>'
               + line_chart(chart_rows, [("spot", SPOT, "spot"), ("twap", TWAP, "TWAP")], "price by round",
                            lambda v: v / MILLION, price)
               + "</div><div><h3>LPT burned and minted</h3>"
               + line_chart(chart_rows, [("burned", BURNED, "burned"), ("minted", MINTED, "minted")],
                            "LPT burned and minted by round", lambda v: v / LPT, lambda v: f"{lpt(v)} LPT")
               + "</div></div>")
    out.append(table(["round", round_word(f), "spot USDC per LPT", "TWAP USDC per LPT", "USDC spent", "LPT bought",
                      "LPT burned", "LPT minted", "USDC held after", "refused"],
                     [[r["round"], r["chain_round"], usdc(r["spot_micro_usdc"]),
                       "–" if r["twap_x112"] is None else twap_price(r["twap_x112"]), usdc(r["usdc_in_micro_usdc"]),
                       lpt(r["lpt_out_wei"]), lpt(r["burned_wei"]), lpt(r["minted_wei"]), usdc(r["held_micro_usdc"]),
                       (r["refused"] or {}).get("code", "")] for r in rows],
                     ["drain" if r["drain"] else "" for r in rows]))
    if b["check"]:
        out.append(f'<p class="bad">These buys <b>do not reconcile</b> with the calculator\'s buyback case'
                   f" ({E(b['check']['code'])}): {E(model(f, b['check']['detail']))}.</p>")
    else:
        out.append('<p class="note">' + ("These figures are the calculator's buyback case for the record's trades,"
                                          " tickets and announcements." if fast else
                                          "These figures are the chain's: the pool's reserves, the Bought events and"
                                          " the Broker's balance, and they match the calculator's buyback case for the"
                                          " same trades, tickets and announcements at the chain's places.") + "</p>")
    out.append(bonded_table(f))
    return "".join(out)


def credited_said(b: dict) -> str:
    """Where what the buys did not burn went (R-28), or nothing when they burned all they bought."""
    c = b.get("credited")
    if not c:
        return ""
    if "bonded" in b:
        total = sum(int(v) for x in b["bonded"] for v in x["bonded_wei"].values())
        return (f" Under the candidate nothing was burned: <b>{lpt(total)} LPT</b> that the rulebook would burn was"
                " bonded to the nodes whose fees paid for it, each by the network's share of its fees, and counts as"
                " its stake from the round after the buy (the table below); of what was bought,"
                f" {lpt(c['treasury_wei'])} LPT went to the treasury, {lpt(c['validators_wei'])} LPT to the validators'"
                f" V(R) and {lpt(c['nodes_wei'])} LPT to the nodes' N(R) of the round bought in.")
    return (f" Of what was not burned, {lpt(c['treasury_wei'])} LPT went to the treasury, {lpt(c['validators_wei'])} LPT"
            f" to the validators' V(R) and {lpt(c['nodes_wei'])} LPT to the nodes' N(R) of the round bought in, which"
            " that round's share mint and claims pay out, in the run or after it; what the claims do not pay stays in"
            " Claims, since the run makes no closing burn.")


def bonded_table(f: dict) -> str:
    """Under a candidate that bonds, each buy's LPT bonded to each node: one row a buy, one column a node."""
    b = f["buyback"]
    if not b.get("bonded"):
        return ""
    nodes = list(dict.fromkeys([*f["nodes"], *(n for x in b["bonded"] for n in x["bonded_wei"])]))
    exact = lambda wei: f"{int(wei) // LPT:,}.{int(wei) % LPT:018d}"  # noqa: E731 - to the wei, as the stakes count it
    return ("<h3>LPT bonded by each buy, by node</h3>"
            + table([round_word(f)] + [f"{n}, LPT" for n in nodes],
                    [[x["chain_round"]] + [exact(x["bonded_wei"].get(n, "0")) for n in nodes] for x in b["bonded"]])
            + '<p class="note">These bonds are the record\'s: what the calculator\'s ledger that took each buy'
              " credited as the run went, which reconciliation replays from the record.</p>")


def buyback_section(b: dict, t: dict, f: dict) -> str:
    """The buy after the drain: what it bought and burned against what was minted, at what invented price.
    A fast run has no chain: its buy is the calculator's buyback case."""
    fast = f["way"] == "fast"
    split = b["split_millionths"]
    out = (f" After the drain the run seeded the test pool with {usdc(b['pool_usdc_micro_usdc'])} USDC and"
           f" {lpt(b['pool_lpt_wei'])} LPT: <b>{E(b['price'])} USDC per LPT, an invented price</b>, not a market's, so"
           " the LPT bought and burned depend on it.")
    out += (f" The buyback had {usdc(b['held_before_micro_usdc'])} USDC of the network's." if fast else
            f" The Broker held {usdc(b['held_before_micro_usdc'])} USDC of the network's for the buyback.")
    if b["held_before_micro_usdc"] != b["network_micro_usdc"]:
        out += " That is not the network's share of the record's fees."
    if any(x["usdc_in_micro_usdc"] is not None for x in b["buys"]):  # the buy took effect: its receipt
        out += (f" {'In the calculator' if fast else 'On the chain'}, one buy spent {usdc(b['usdc_in_micro_usdc'])} USDC"
                f" and bought {lpt(b['lpt_out_wei'])} LPT, of which <b>{lpt(b['burned_wei'])} LPT was burned</b> (burn"
                f" share {pct(split['burn'])}; of the rest, treasury {pct(split['treasury'])} and validators {pct(split['validator'])}),"
                f" against <b>{lpt(t['minted_wei'])} LPT minted</b>.") + credited_said(b)
    else:
        codes = ", ".join(E(x["refused"] or "") for x in b["buys"])
        out += (f" In the calculator's buyback case the buy bought nothing: refused with {codes}." if fast else
                f" The buy bought nothing: refused with {codes}.")
    left = b["held_after_micro_usdc"]
    out += ((f" {usdc(left)} USDC of the network's was not spent: a buy takes at most what the slippage bound allows,"
             " and the run makes one.") if left else " All of the network's USDC was spent.") + "</p>"
    rows = [[x["chain_round"], x["refused"] or "bought", "–" if x["usdc_in_micro_usdc"] is None else usdc(x["usdc_in_micro_usdc"]),
             "–" if x["lpt_out_wei"] is None else lpt(x["lpt_out_wei"]), "–" if x["burned_wei"] is None else lpt(x["burned_wei"]),
             "–" if x["max_in_micro_usdc"] is None else usdc(x["max_in_micro_usdc"]),
             "–" if x["twap_x112"] is None else twap_price(x["twap_x112"])] for x in b["buys"]]
    out += table([round_word(f), "buy", "USDC in", "LPT bought", "LPT burned", "most USDC the bound allowed",
                  "TWAP, USDC per LPT"], rows)
    if b["check"]:
        out += ('<p class="bad">The buy above <b>does not reconcile</b> with the calculator\'s buyback case for the'
                f" record's tickets ({E(b['check']['code'])}): {E(model(f, b['check']['detail']))}.</p>" if fast else
                '<p class="bad">The buy above is what the chain showed, and it <b>does not reconcile</b> with the'
                f" calculator's buyback case for the same tickets and steps ({E(b['check']['code'])}):"
                f" {E(b['check']['detail'])}.</p>")
    elif fast:
        out += ('<p class="note">These figures are the calculator\'s buyback case for every ticket the record settled,'
                " then the seed, a poke and the buy in the round after the last.</p>")
    else:
        out += ('<p class="note">These figures are the chain\'s, the Bought event and the Broker\'s balance, and they match'
                " the calculator's buyback case for the same tickets and steps.</p>")
    return out + bonded_table(f)


def page(title: str, body: list[str], f: dict) -> str:
    data = json.dumps(f, sort_keys=True).replace("</", "<\\/")
    return ("<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<title>{E(title)}</title><style>{STYLE}</style></head><body>\n" + "\n".join(body)
            + f'\n<script type="application/json" id="figures">{data}</script>\n</body></html>\n')


# --- the folder ------------------------------------------------------------------

def write(folder: Path, to: Path | None = None) -> Path:
    to = Path(to) if to else Path(folder) / NAME
    to.write_text(render(figures_of(folder)))
    return to


def embedded(text: str) -> dict:
    start = text.index('<script type="application/json" id="figures">') + len('<script type="application/json" id="figures">')
    return json.loads(text[start:text.index("</script>", start)].replace("<\\/", "</"))


def verify(folder: Path, text: str) -> list[str]:
    """What is wrong with a report of this record, or nothing: each round's
    kept, eligible and capped in its data block against the calculator for
    the record's fees, stake and tickets; the data block against the figures
    made again; and the page against the one those figures give."""
    found = []
    try:
        f = embedded(text)
    except ValueError as error:
        return [f"the report has no readable data block: {error}"]
    s, run, acts, rounds, _ = load(folder)
    for line, row in zip(rounds, f["per_round"]):
        o = line["orchestrators"]
        tickets = {n: record.tickets_of(o[n]) for n in o} if all("tickets_micro_usdc" in x for x in o.values()) else None
        calc = figures.round_figures(line["chain_round"], {n: x["fees"] for n, x in o.items()},
                                     {n: int(x["stake_wei"]) for n, x in o.items()},
                                     s.in_force(line["round"]) if s is not None else {}, tickets,
                                     rules=s.candidate if s is not None else None)
        if row["capped_wei"] != calc["capped_wei"]:
            found.append(f"round {row['round']}: the report's capped_wei {row['capped_wei']}, the calculator's"
                         f" {calc['capped_wei']}")
        for n, x in row["nodes"].items():
            if x["eligible_wei"] != calc["nodes"][n]["eligible_wei"]:
                found.append(f"round {row['round']}: the report's eligible_wei for {n} {x['eligible_wei']}, the"
                             f" calculator's {calc['nodes'][n]['eligible_wei']}")
            if tickets is not None and x["kept"] != calc["nodes"][n]["kept"]:
                found.append(f"round {row['round']}: the report's kept for {n} {x['kept']}, the calculator's"
                             f" {calc['nodes'][n]['kept']}")
    if f["buyback"]["ran"] and s is not None:
        found_buy = record.buyback_differs(s, run, rounds, acts)
        if found_buy:
            found.append(f"the record's buy does not reconcile with the calculator: {found_buy[0]}: {found_buy[1]}")
    if len(f["per_round"]) != len(rounds):
        found.append(f"the report has {len(f['per_round'])} rounds, the record {len(rounds)}")
    again = figures_of(folder)
    if f != again:
        found += [f"the report's {d}" for d in record.differences(f, again)][:10]
    elif render(again) != text:
        found.append("the page is not the one its figures give: its text was changed")
    return found
