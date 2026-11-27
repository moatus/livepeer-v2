"""The run report: one HTML page beside a run record that a person opens in
a browser, with no network and no script, to see what the run showed.

It leads with the outcome and the figures a person would quote, then for
each node its stake share and fee share by round, with its reward share,
the smaller of the two (R-08), then eligible reward against what was
minted and what the stake cap left, then the tables by round and for the
run: fees and the network's half, each operator's fees kept less the
file's assumed cost beside its LPT, and each delegator's yield, by strategy.

Every figure is the record's, and every figure a rule defines is the
calculator's: kept, eligible_wei and capped_wei come from figures.py for
the record's fees, stake and tickets, and a delegator's or an operator's
LPT from the calculator's ledger replaying the record's acts. Where the
record's own figure differs from the calculator's, the page says so in
that round. Delegators' yields (formats/README.md) are given, with each
strategy's count, mean, minimum and maximum, only when that replay gives
every node's stake and every holder's parts withdrawn as the record has
them and every claim minted its earning round's eligible reward; a mint
that differs is shown as an observation and left out of every minted
figure. Nothing here computes a rule. A buy after the drain is shown
as the chain gave it: its figures are the Bought
event's and the Broker's balance, beside what reconciliation against the
calculator's buyback case found, and `verify` fails a page of a buy that
does not reconcile.

A record in an older format, which today's reader refuses, still gets a
page: it shows what the record holds and says in words what it lacks.

The page carries its figures as a JSON block. `verify` makes the figures
again from the record and the calculator, checks the block against them,
and checks the page is exactly the one those figures give, so a changed
digit anywhere fails.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

import figures
import record
import scenario

NAME = "report.html"
LPT = scenario.LPT_WEI
MILLION = scenario.MILLION
# A delegator act on stake and rewards, as the calculator's ledger step: (step action, its fields from the line).
LEDGER_ACTS = {
    "bond": "bond", "unbond": "unbond", "rebond": "rebond", "transfer": "transfer",
    "withdraw-unbonded": "withdraw_unbonded", "withdraw-parts": "withdraw_parts",
    "withdraw-fees": "withdraw_fees", "claim": "claim",
}
SAYS = {
    record.RECONCILED: "Every micro-USDC the apps booked settled on the chain, and every figure a rule defines"
                       " is the calculator's.",
    record.BOOKED_UNSETTLED: "When the run ended, an app had booked more on a node than ever settled.",
    record.SETTLED_OVER_BOOKED: "An app paid a node more than its jobs explain.",
    record.CALCULATOR_DIFFERS: "A figure the run read differs from the calculator's for the same fees and stake.",
    record.INCOMPLETE: "The run stopped early, or its record does not hold together.",
}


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


# --- the calculator's ledger, replaying the record's acts ----------------------------

def ledger_steps(s: scenario.Scenario, acts: list[dict], rounds: list[dict]) -> tuple[list[dict], str | None]:
    """The record as the calculator's ledger steps: the nodes and starting
    bonds the round before the file's first, one payer funded with every fee,
    each round's tickets as redeems, each act on stake that succeeded in the
    chain round of its file round, and each node's stake observed. Or the
    reason it cannot be."""
    at = rounds[0]["chain_round"] - 1
    steps: list[dict] = []

    def add(**step) -> None:
        steps.append({k: (str(v) if isinstance(v, int) else v) for k, v in step.items()})
    for o in s.orchestrators:
        add(round=at, action="register", node=o.name)
    for holder, node, lpt in ([(o.name, o.name, o.self_stake_lpt) for o in s.orchestrators]
                              + [(d.name, d.start_on, d.lpt) for d in s.delegators]):
        if lpt:
            add(round=at, action="grant_lpt", to=holder, amount_wei=lpt * LPT)
            add(round=at, action="bond", holder=holder, node=node, amount_wei=lpt * LPT)
    add(round=at, action="fund", payer="apps", deposit_micro_usdc=sum(line["fees_micro_usdc"] for line in rounds),
        earmark_micro_usdc=0)
    by_round = record.by_round_of(acts)
    ticket = 0
    for line in rounds:
        r = line["chain_round"]
        for n, o in line["orchestrators"].items():
            for gross, count in o["tickets_micro_usdc"].items():
                for _ in range(count):
                    ticket += 1
                    add(round=r, action="redeem", ticket=f"t{ticket}", payer="apps", node=n, created_round=r,
                        face_micro_usdc=int(gross))
        for a in by_round.get(line["round"], []):
            if a["act"] == "job" or a["outcome"] != "succeeded":
                continue
            action = LEDGER_ACTS.get(a["act"])
            if action is None:
                return [], f"the calculator's ledger has no step here for {a['act']}"
            step = {"round": r, "action": action}
            if a["act"] == "claim":
                step.update(caller=a["who"], node=a["node"], earned_round=a["earned_round"], score=figures.SCORE)
            else:
                step["holder"] = a["who"]
                for key in ("node", "from", "to", "amount_wei"):
                    if key in a:
                        step[key] = a[key]
                if "earned_rounds" in a:
                    step["rounds"] = [str(x) for x in a["earned_rounds"]]
            add(**step)
        for o in s.orchestrators:
            add(round=r, action="observe_stake", node=o.name)
    return steps, None


def ledger(s: scenario.Scenario, steps: list[dict]) -> dict:
    calculate, parameters, _ = figures.changed_calculator(tuple(sorted(s.deployment.items())))
    steps = [dict(x, step=str(i)) for i, x in enumerate(steps, 1)]
    return calculate("ledger", {"steps": steps}, parameters, {})


def holders_lpt(s: scenario.Scenario, acts: list[dict], rounds: list[dict]) -> tuple[dict | None, str | None]:
    """Each holder's LPT reward over the run, the calculator's: what its parts
    withdrawn in the run and those still to withdraw of the rounds claimed in
    it come to, as the ledger with every part withdrawn after the last round
    less the ledger with none. It is checked against the record first: the
    ledger refuses none of the record's acts, each node's stake is the
    record's in every round, and each holder's parts withdrawn are what the
    chain paid it (received_wei). Or None and the reason."""
    steps, why = ledger_steps(s, acts, rounds)
    if why:
        return None, why
    try:
        out = ledger(s, steps)
    except ValueError as error:
        return None, f"the calculator refused the replay of the record's acts: {error}"
    if out["refused"]:
        first = out["refused"][0]
        return None, (f"the calculator refuses {len(out['refused'])} of the record's acts, the first"
                      f" {steps[int(first['step']) - 1]['action']} with {first['code']}")
    stake = {x["step"]: x["stake_wei"] for x in out["observed"]}
    by_chain = {line["chain_round"]: line for line in rounds}
    for i, x in enumerate(steps, 1):
        if x["action"] == "observe_stake":
            want = by_chain[int(x["round"])]["orchestrators"][x["node"]]["stake_wei"]
            if str(stake[str(i)]) != want:
                return None, (f"the calculator's replay gives {x['node']} {stake[str(i)]} wei of stake in chain round"
                              f" {x['round']}, the record {want}")
    without = ledger(s, [x for x in steps if x["action"] != "withdraw_parts"])
    received: dict[str, int] = {}
    for a in acts:
        if a["act"] == "withdraw-parts" and a["outcome"] == "succeeded":
            received[a["who"]] = received.get(a["who"], 0) + int(a["received_wei"])
    holders = [o.name for o in s.orchestrators] + [d.name for d in s.delegators]
    for h in holders:
        got = int(out["lpt_wei"].get(h, 0)) - int(without["lpt_wei"].get(h, 0))
        if got != received.get(h, 0):
            return None, f"the calculator's replay pays {h} {got} wei of parts, the chain {received.get(h, 0)}"
    claimed = sorted({(a["node"], a["earned_round"]) for a in acts if a["act"] == "claim" and a["outcome"] == "succeeded"})
    after = rounds[-1]["chain_round"] + 1
    end = [{"round": str(after), "action": "withdraw_parts", "holder": h, "node": n, "rounds": [str(e)]}
           for h in holders for n, e in claimed]
    every = ledger(s, steps + end)
    return {h: int(every["lpt_wei"].get(h, 0)) - int(without["lpt_wei"].get(h, 0)) for h in holders}, None


# --- the figures --------------------------------------------------------------------

def figures_of(folder: Path) -> dict:
    """Every figure the page shows, from the record and the calculator."""
    s, run, acts, rounds, refused = load(folder)
    out = {"name": run.get("name"), "way": run.get("way"), "rounds": run.get("rounds"),
           "first_chain_round": run.get("first_chain_round"), "outcome": run.get("outcome"),
           "reconciled_again": None, "refused": refused, "lacks": lacks(rounds, run) if refused else [],
           "nodes": [], "per_round": [], "run": None, "unsettled": [], "never_minted": None,
           "buyback": None, "delegators": None, "delegators_why": None,
           "delegators_usdc": None, "mint_differs": [], "stand_ins": run.get("stand_ins", [])}
    if s is not None and refused is None:
        out["reconciled_again"] = record.reconcile(s, run, acts, rounds)
    if not rounds:
        out["delegators_why"] = "the record has no round lines"
        return out
    nodes = list(rounds[0]["orchestrators"])
    out["nodes"] = nodes
    changed = s.deployment if s is not None else {}
    claims = {}  # (node, earned chain round): minted
    for a in acts:
        if a["act"] == "claim" and a["outcome"] == "succeeded":
            claims[(a["node"], a["earned_round"])] = claims.get((a["node"], a["earned_round"]), 0) + int(a["minted_wei"])
    for line in rounds:
        o = line["orchestrators"]
        fees = {n: o[n]["fees"] for n in nodes}
        stake = {n: int(o[n]["stake_wei"]) for n in nodes}
        tickets = {n: record.tickets_of(o[n]) for n in nodes} if all("tickets_micro_usdc" in o[n] for n in nodes) else None
        calc = figures.round_figures(line["chain_round"], fees, stake, changed, tickets)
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
    out["mint_differs"] = check_mints(per, rounds, acts)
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
    for n in nodes:
        total["nodes"][n]["eligible_wei"] = str(sum(int(r["nodes"][n]["eligible_wei"]) for r in per))
        total["nodes"][n]["minted_wei"] = str(sum(int(r["nodes"][n]["minted_wei"]) for r in per
                                                  if r["nodes"][n]["mint_checked"]))
        total["nodes"][n]["own_lpt_wei"] = None
        # Over every recorded round: the node's fees over all fees, and its round-start stake summed over all stake summed.
        total["nodes"][n]["fee_share"] = record.share(total["nodes"][n]["fees"], total["fees"])
        total["nodes"][n]["stake_share"] = record.share(sum(int(r["nodes"][n]["stake_wei"]) for r in per),
                                                 sum(int(x["stake_wei"]) for r in per for x in r["nodes"].values()))
    total["played_rounds"] = len(played)
    out["run"] = total
    out["buyback"] = buyback(s, run, rounds, total["network"])
    if refused is None and s is not None:
        out["unsettled"] = [{"app": app, "node": node, "micro_usdc": v}
                            for (app, node), v in sorted(record.balance(acts, rounds).items()) if v > 0]
    delay = (changed.get("reward_delay_rounds") or scenario.rulebook_parameters()["reward_delay_rounds"])
    last = per[-1]["chain_round"]
    closes = [r["chain_round"] + delay + record.CLAIM_WINDOW for r in per]
    out["never_minted"] = {"delay": delay, "window": record.CLAIM_WINDOW, "last_chain_round": last,
                           "first_closes": closes[0], "final_rounds": sum(1 for c in closes if c < last)}
    delegators(out, s, run, acts, rounds, claims, refused)
    return out


def check_mints(per: list[dict], rounds: list[dict], acts: list[dict]) -> list[str]:
    """Each claim's mint against the calculator's eligible reward of its
    earning round (every score is 10^6), and each round's minted on the chain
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
        if a["minted_wei"] != node["eligible_wei"]:
            node["mint_checked"] = False
            said = (f"{a['node']}'s claim of chain round {a['earned_round']} minted {a['minted_wei']} wei, the calculator's"
                    f" eligible reward is {node['eligible_wei']}")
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


def buyback(s, run: dict, rounds: list[dict], network: int) -> dict:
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
    found = record.buyback_differs(s, run, rounds)
    return {"ran": True, "network_micro_usdc": network, "held_before_micro_usdc": b["held_before_micro_usdc"],
            "pool_usdc_micro_usdc": b["pool_usdc_micro_usdc"], "pool_lpt_wei": b["pool_lpt_wei"],
            "price": record.price(b["pool_usdc_micro_usdc"], int(b["pool_lpt_wei"]) // LPT),
            "split_millionths": b["split_millionths"], "buys": buys,
            "usdc_in_micro_usdc": sum(x["usdc_in_micro_usdc"] for x in done),
            "lpt_out_wei": str(sum(int(x["lpt_out_wei"]) for x in done)),
            "burned_wei": str(sum(int(x["burned_wei"]) for x in done)),
            "held_after_micro_usdc": b["held_after_micro_usdc"],
            "check": None if found is None else {"code": found[0], "detail": found[1]}}


def twap_price(twap_x112: str) -> str:
    """A TWAP in micro-USDC per wei times 2^112 as USDC per LPT, to the millionth, rounded."""
    v = (2 * int(twap_x112) * 10**18 + 2**112) // (2 * 2**112)
    return f"{v // MILLION:,}.{v % MILLION:06d}"


def delegators(out: dict, s, run: dict, acts: list[dict], rounds: list[dict], claims: dict, refused) -> None:
    """Each operator's own LPT and each delegator's LPT reward and yield, and
    by strategy; or why not."""
    fee_share = any(a["act"] in ("set-fee-share", "withdraw-fees") for a in acts)
    out["delegators_usdc"] = ("Nodes shared fees in this run; this page does not yet show delegators' USDC fees." if fee_share
                              else "No node shared its fees with its holders in this run: at the rulebook's default fee"
                              " share a node keeps all of its half, so no delegator earned USDC.")
    if s is None:
        out["delegators_why"] = "the record's scenario file cannot be read today"
        return
    if not claims:
        out["delegators_why"] = (f"no node claimed in this run, so no LPT was minted and nobody earned any;"
                                 f" the nodes' eligible reward, {lpt(out['run']['eligible_wei'])} LPT, was left unclaimed")
        return
    if refused is not None:
        out["delegators_why"] = "this record predates per-holder figures: today's reader refuses it"
        return
    if out["mint_differs"]:
        out["delegators_why"] = ("a claim's mint differs from the calculator's eligible reward, so no holder's part can be"
                                 f" checked: {out['mint_differs'][0]}")
        return
    got, why = holders_lpt(s, acts, rounds)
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
    by_round = record.by_round_of(acts)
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

STYLE = """
body{font:15px/1.5 system-ui,sans-serif;color:#0b0b0b;background:#fcfcfb;max-width:1100px;margin:2em auto;padding:0 1em}
h1{font-size:1.6em;margin-bottom:.2em}h2{margin-top:2em;border-bottom:1px solid #ddd}h3{margin-bottom:.3em}
.sub{color:#52514e}.outcome{padding:.8em 1em;border-radius:6px;margin:1em 0;border-left:6px solid}
.ok{background:#eef7f0;border-color:#008300}.bad{background:#fdf0ee;border-color:#e34948}
.tiles{display:flex;flex-wrap:wrap;gap:12px;margin:1em 0}.tile{flex:1 1 200px;border:1px solid #e2e1dc;border-radius:6px;padding:.6em .8em}
.tile b{display:block;font-size:1.4em}.tile span{color:#52514e;font-size:.9em}
table{border-collapse:collapse;margin:.5em 0 1.5em;font-size:13px}th,td{padding:3px 8px;border-bottom:1px solid #eee;text-align:right}
th{background:#f3f2ef;position:sticky;top:0}td:first-child,th:first-child{text-align:left}
tr.drain td{color:#7a7974}tr.differs td{background:#fdf0ee}.note{color:#52514e;font-size:.92em}
.charts{display:flex;flex-wrap:wrap;gap:16px}.legend span{display:inline-block;margin-right:1em}
.sw{display:inline-block;width:14px;height:4px;vertical-align:middle;margin-right:4px}
svg text{font:11px system-ui,sans-serif;fill:#52514e}
"""
STAKE, FEE, REWARD, MINTED, UNMINTED, CAPPED = "#2a78d6", "#eb6834", "#c9c7bf", "#1baf7a", "#a7dfc9", "#b9b8b2"
DISPUTED = "#f2a7a6"  # a claimed entitlement whose mint the calculator does not agree with
DISPUTED_LABEL = "disputed: not checked"


def share_chart(node: str, per: list[dict]) -> str:
    """A node's stake share and fee share by round on one 0 to 100% axis,
    the reward share, the smaller of the two, shaded beneath."""
    w, h, left, top, bottom = 520, 220, 40, 10, 30
    n = len(per)
    xs = [left + (w - left - 10) * (i + 0.5) / n for i in range(n)]

    def y(ppm: int) -> float:
        return top + (h - top - bottom) * (1 - ppm / MILLION)
    parts = [f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img"'
             f' aria-label="{E(node)}: stake share and fee share by round">']
    for p in (0, 250000, 500000, 750000, 1000000):
        parts.append(f'<line x1="{left}" x2="{w - 10}" y1="{y(p):.1f}" y2="{y(p):.1f}" stroke="#e2e1dc"/>'
                     f'<text x="{left - 4}" y="{y(p) + 4:.1f}" text-anchor="end">{p // 10000}%</text>')
    step = max(1, n // 10)
    for i, r in enumerate(per):
        if i % step == 0 or i == n - 1:
            parts.append(f'<text x="{xs[i]:.1f}" y="{h - 12}" text-anchor="middle">{r["round"]}</text>')
    parts.append(f'<text x="{(w + left) / 2:.0f}" y="{h - 1}" text-anchor="middle">round</text>')
    bw = (w - left - 10) / n
    for i, r in enumerate(per):
        x = r["nodes"][node]
        if x["reward_share"] is not None and x["reward_share"] > 0:
            parts.append(f'<rect x="{xs[i] - bw / 2 + gap(bw) / 2:.1f}" y="{y(x["reward_share"]):.1f}" width="{bw - gap(bw):.1f}"'
                         f' height="{y(0) - y(x["reward_share"]):.1f}" fill="{REWARD}"><title>round {r["round"]}:'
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
            parts.append(f'<polyline points="{" ".join(seg)}" fill="none" stroke="{colour}" stroke-width="2"/>')
        for i, r in enumerate(per):
            v = r["nodes"][node][key]
            if v is not None:
                label = "stake share" if key == "stake_share" else "fee share"
                parts.append(f'<circle cx="{xs[i]:.1f}" cy="{y(v):.1f}" r="3" fill="{colour}" stroke="#fcfcfb">'
                             f'<title>round {r["round"]}: {label} {pct(v)}</title></circle>')
    parts.append("</svg>")
    return "".join(parts)


def reward_chart(per: list[dict]) -> str:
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
        parts.append(f'<line x1="{left}" x2="{w - 10}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#e2e1dc"/>'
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
                             f' height="{max(y(base) - y(base + value) - 2, 0.5):.1f}" fill="{colour}" rx="2">'
                             f'<title>round {r["round"]}: {label} {lpt(value)} LPT</title></rect>')
            base += value
        if unchecked:  # a claim of this round minted other than the calculator's eligible reward: not shown as minted
            parts.append(f'<rect x="{x0:.1f}" y="{y(base):.1f}" width="{width:.1f}" height="{y(0) - y(base):.1f}"'
                         f' fill="none" stroke="#e34948" stroke-width="2"><title>round {r["round"]}: the mint of'
                         f' {E(", ".join(unchecked))}\'s claim differs from the calculator\'s eligible reward; it is not'
                         " shown as minted</title></rect>")
        if i % step == 0 or i == n - 1:
            parts.append(f'<text x="{x0 + width / 2:.1f}" y="{h - 12}" text-anchor="middle">{r["round"]}</text>')
    parts.append(f'<text x="{(w + left) / 2:.0f}" y="{h - 1}" text-anchor="middle">round (earning)</text>')
    parts.append(f'<text x="12" y="{h / 2:.0f}" transform="rotate(-90 12 {h / 2:.0f})" text-anchor="middle">LPT</text>')
    parts.append("</svg>")
    return "".join(parts)


def table(head: list[str], rows: list[list], classes: list[str] | None = None) -> str:
    out = ["<table><tr>" + "".join(f"<th>{E(h)}</th>" for h in head) + "</tr>"]
    for i, row in enumerate(rows):
        cls = f' class="{classes[i]}"' if classes and classes[i] else ""
        out.append(f"<tr{cls}>" + "".join(f"<td>{E(str(c))}</td>" for c in row) + "</tr>")
    return "".join(out) + "</table>"


def outcome_block(f: dict) -> str:
    o = f["outcome"] or {"code": record.INCOMPLETE, "round": None, "detail": "run.json holds no outcome"}
    code = o["code"]
    where = f" at round {o['round']}" if o.get("round") is not None else ""
    lines = [f"<b>{E(code)}{E(where)}.</b> {E(SAYS.get(code, ''))}"]
    if o.get("detail") and not (code == record.BOOKED_UNSETTLED and f["unsettled"]):
        lines.append(f"The run found: {E(o['detail'])}.")
    if code == record.BOOKED_UNSETTLED and f["unsettled"]:
        for u in f["unsettled"]:
            lines.append(f"{E(u['app'])} booked {usdc(u['micro_usdc'])} USDC ({u['micro_usdc']:,} micro-USDC) of jobs on"
                         f" {E(u['node'])} that never settled. A node's fees are what settled on the chain, so that amount"
                         " is in no round's fees and no reward figure.")
        lines.append("The rule figures of every round, the ones before included, are still the calculator's for the"
                     " fees and stake the run read: the outcome is about money that never moved, not about the reward rule.")
    elif code == record.SETTLED_OVER_BOOKED:
        lines.append(f"The figures of the rounds before{E(where)} are the calculator's; from that round an app's own"
                     " account of what it paid no longer explains the chain.")
    elif code == record.CALCULATOR_DIFFERS:
        lines.append("This page shows the calculator's figures in every round, and marks each round where the record's"
                     " own figure differs.")
    elif code == record.INCOMPLETE:
        lines.append(f"The page shows the {len(f['per_round'])} round(s) the record holds.")
    again = f["reconciled_again"]
    if again is not None and again["code"] != code:
        lines.append(f"Reconciled again today, the record gives {E(again['code'])}: {E(again['detail'])}.")
    cls = "ok" if code == record.RECONCILED else "bad"
    older = ""
    if f["refused"]:
        predates = (" It does not hold: " + "; ".join(E(x) for x in f["lacks"]) + ".") if f["lacks"] else ""
        older = (f'<p class="note">This record is in an older format, which today\'s record reader does not take, so'
                 f" its outcome is the one the run wrote, not reconciled again.{predates}"
                 f" The reader's reason: {E(f['refused'])}.</p>")
    return f'<div class="outcome {cls}">' + "<br>".join(lines) + "</div>" + older


def headline(f: dict) -> str:
    t, per, nodes = f["run"], f["per_round"], f["nodes"]
    played = [r for r in per if not r["drain"]] or per
    half = played[len(played) // 2:]

    def balance(rows):
        e = sum(int(r["eligible_wei"]) for r in rows)
        return record.share(e, e + sum(int(r["capped_wei"]) for r in rows))
    end = played[-1]  # the file's last round the record holds: the drain settles what is left, so it is no measure

    def mean(rows, n, key):
        """A node's mean share over these rounds, in millionths, floored; rounds where it has none left out."""
        got = [r["nodes"][n][key] for r in rows if r["nodes"][n][key] is not None]
        return sum(got) // len(got) if got else None
    unchecked = int(t["minted_unchecked_wei"])
    if unchecked:
        minted = (f"{lpt(t['minted_wei'])} LPT", f"minted by claims the calculator agrees with, of {lpt(t['eligible_wei'])}"
                  f" LPT eligible; claims that differ from it minted {lpt(unchecked)} LPT more, not counted (see the"
                  " red rounds)")
    elif int(t["minted_wei"]):
        minted = (f"{lpt(t['minted_wei'])} LPT", f"minted by claims, of {lpt(t['eligible_wei'])} LPT eligible")
    else:
        minted = ("no LPT minted", f"no node claimed; {lpt(t['eligible_wei'])} LPT was eligible")
    tiles = [
        (f"{usdc(t['fees'])} USDC", f"fees settled; the network's half {usdc(t['network'])} USDC"),
        (pct(balance(per)), f"of the nodes' emission earned over all {len(per)} recorded rounds, the drain included"
                            f" ({pct(balance(half))} over the last {len(half)} of the file's rounds the record holds, the drain left out);"
                            " the rest is capped_wei: the stake cap, rounding, and rounds with no fees or no stake"),
        minted,
        (", ".join(f"{n} {pct(mean(half, n, 'stake_share'))} against {pct(mean(half, n, 'fee_share'))}" for n in nodes),
         f"mean stake share against mean fee share over the last {len(half)} of the file's rounds the record holds, the"
         f" drain left out; in round {end['round']}, the file's last it holds: "
         + ", ".join(f"{n} {pct(end['nodes'][n]['stake_share'])} against {pct(end['nodes'][n]['fee_share'])}"
                     for n in nodes)),
    ]
    b = f["buyback"]
    if b["ran"] and int(b["burned_wei"]):
        tiles.append((f"{lpt(b['burned_wei'])} LPT burned " + ("in the calculator" if f["way"] == "fast" else "on the chain"),
                      f"against {lpt(t['minted_wei'])} LPT minted: one buy with {usdc(b['usdc_in_micro_usdc'])} of the"
                      f" network's USDC, the test pool seeded at a stand-in price of {b['price']} USDC per LPT"
                      + ("; it does not reconcile with the calculator" if b["check"] else "")))
    if f["delegators"]:
        tiles.append((", ".join(f"{x['strategy']} {pct(x['yield_mean_ppm'])}" for x in f["delegators"]["by_strategy"]),
                      "delegators' mean yield by strategy: LPT reward over the run on simulated bonded LPT,"
                      " not a yearly rate"))
    tiles.append((", ".join(f"{n} {usdc(t['nodes'][n]['profit'])}" for n in nodes),
                  "operators' USDC profit: fees kept less the file's assumed cost (LPT not priced)"))
    return '<div class="tiles">' + "".join(f'<div class="tile"><b>{E(a)}</b><span>{E(b)}</span></div>'
                                           for a, b in tiles) + "</div>"


def render(f: dict) -> str:
    title = f"{f['name']}: {f['way']} run"
    body = [f"<h1>{E(title)}</h1>",
            f'<p class="sub">{f["rounds"]} rounds from chain round {f["first_chain_round"]};'
            f" {len(f['nodes'])} node(s). Every figure is the run record's; every figure a rule defines is the"
            " calculator's.</p>", outcome_block(f)]
    if not f["per_round"]:
        body.append("<p>The record has no round lines, so there are no figures to show.</p>")
        return page(title, body, f)
    t, per, nodes = f["run"], f["per_round"], f["nodes"]
    body.append(headline(f))
    if f["way"] == "fast":
        body.append('<p class="note">A fast run has no chain: it assumes every job settles in the round it was sent,'
                    " with no latency or gas; run.json lists its stand-ins.</p>")
    body.append("<h2>Stake share against fee share</h2>")
    body.append('<p class="note">A node\'s reward share is the smaller of its fee share and its stake share (R-08):'
                " where the stake line is above the fee line, its fees cap it; below, its stake does. The rounds after"
                " the file's last are the drain, with no jobs sent. Hover a point for its value.</p>")
    body.append(f'<p class="legend"><span><i class="sw" style="background:{STAKE}"></i>stake share</span>'
                f'<span><i class="sw" style="background:{FEE}"></i>fee share</span>'
                f'<span><i class="sw" style="background:{REWARD};height:10px"></i>reward share, the smaller</span></p>')
    body.append('<div class="charts">' + "".join(f"<div><h3>{E(n)}</h3>{share_chart(n, per)}</div>" for n in nodes)
                + "</div>")
    body.append("<h2>Reward: eligible, minted and capped</h2>")
    body.append('<p class="note">Each bar is a round\'s nodes\' part of the emission, as the calculator divides it:'
                " what claims minted for that earning round, what was eligible and not minted by the run's end, and"
                " capped_wei: what the stake cap and rounding leave, and the whole part in a round with no fees or no stake."
                " A red outline marks a round one of whose claims minted other than the calculator's eligible reward:"
                " that mint is not shown as minted.</p>")
    body.append(f'<p class="legend"><span><i class="sw" style="background:{MINTED};height:10px"></i>minted for the round</span>'
                f'<span><i class="sw" style="background:{UNMINTED};height:10px"></i>eligible, not minted</span>'
                + (f'<span><i class="sw" style="background:{DISPUTED};height:10px"></i>{DISPUTED_LABEL}: claimed, its mint'
                   " not the calculator's</span>" if f["mint_differs"] else "")
                + f'<span><i class="sw" style="background:{CAPPED};height:10px"></i>capped</span></p>')
    body.append(reward_chart(per))
    nm = f["never_minted"]
    if not nm["final_rounds"]:
        final = "so no round's never-minted amount is final at the run's end"
    elif nm["final_rounds"] < len(per):
        final = f"so the never-minted amounts of {nm['final_rounds']} of its {len(per)} rounds are final at the run's end"
    else:
        final = "so every round's never-minted amount is final at the run's end"
    body.append(f'<p>The record\'s <b>capped</b> amount, {lpt(t["capped_wei"])} LPT over the run, is what the stake cap'
                " and rounding leave of the nodes' part, all of it in a round with no fees or no stake: it is final, and is never minted. It is not R-09's never-minted"
                f" amount, which also holds what nobody claimed: {lpt(t['unclaimed_wei'])} LPT was eligible and not"
                f" claimed by the run's end. A round's never-minted amount is final when its claim window closes, at"
                f" the end of its chain round plus the reward delay ({nm['delay']}) plus {nm['window']}; the first"
                f" round's closes at chain round {nm['first_closes']}, and the run's last chain round is"
                f" {nm['last_chain_round']}, {final}.</p>")
    if f["mint_differs"]:
        body.append(f'<p><b>A mint differs from the calculator.</b> {E("; ".join(f["mint_differs"]))}. Those mints'
                    f" ({lpt(t['minted_unchecked_wei'])} LPT) are observations: they are left out of every minted total,"
                    " and no holder's LPT is given.</p>")
    body.append("<h2>Fees, the network's half and the buyback</h2>")
    body.append(f"<p>The apps' fees settled to the nodes came to {usdc(t['fees'])} USDC. Of them the nodes kept"
                f" {usdc(t['kept'])} USDC and the network's half, held for buyback, is {usdc(t['network'])} USDC."
                + (buyback_section(f["buyback"], t, f["way"]) if f["buyback"]["ran"] else
                   f" <b>No buyback ran in this run</b>: nothing was bought or burned, so against the"
                   f" {lpt(t['minted_wei'])} LPT minted by claims there is no burn to set.</p>"))
    body.append("<h2>Operators</h2>")
    body.append('<p class="note">Profit is fees kept less the file\'s assumed cost of the jobs served, in USDC. The LPT'
                " beside it is not priced: minted for the node's claims (shared among its holders), and the operator's"
                " own, its cut and its own bond's parts, the calculator's.</p>")
    rows = []
    for n in nodes:
        x = t["nodes"][n]
        own = "not given: " + f["delegators_why"] if x["own_lpt_wei"] is None and f["delegators_why"] else \
            ("–" if x["own_lpt_wei"] is None else lpt(x["own_lpt_wei"]))
        rows.append([n, usdc(x["fees"]), usdc(x["kept"]), usdc(x["cost"]), usdc(x["profit"]), lpt(x["eligible_wei"]),
                     lpt(x["minted_wei"]), own])
    body.append(table(["node", "fees USDC", "kept USDC", "assumed cost USDC", "profit USDC", "eligible LPT",
                       "minted LPT", "operator's own LPT"], rows))
    body.append("<h2>Delegators</h2>")
    body.append('<p class="note">A delegator\'s yield is its LPT reward over the run divided by its average bonded'
                " stake: a return in simulated LPT on simulated LPT over the run, not a yearly rate. Its LPT reward is its parts"
                " of the rounds its nodes claimed in the run, withdrawn or not, the calculator's ledger replaying the"
                " record's acts. Its bonded stake is sampled at the start of each of the file's rounds the record holds,"
                " the drain left out: its starting bond with its bonds and unbonds before that round (a transfer moves"
                " it, and it stays bonded).</p>")
    d = f["delegators"]
    if d is None:
        body.append(f"<p>No delegator figures: {E(f['delegators_why'])}.</p>")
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
    body.append('<p class="note">Fees are those settled in the round\'s chain round. Minted is what claims minted for'
                " that round as the earning round. Grey rows are the drain; a red row is one where the record's own"
                " figure differs from the calculator's, which is the one shown.</p>")
    rows, classes = [], []
    for r in per:
        rows.append([r["round"], r["chain_round"], usdc(r["fees"]), usdc(r["kept"]), usdc(r["network"]),
                     lpt(r["eligible_wei"]), lpt(r["minted_wei"]), lpt(r["capped_wei"]),
                     "; ".join(r["differs"]) or ("drain" if r["drain"] else "")])
        classes.append("differs" if r["differs"] else ("drain" if r["drain"] else ""))
    rows.append(["run", "", usdc(t["fees"]), usdc(t["kept"]), usdc(t["network"]), lpt(t["eligible_wei"]),
                 lpt(t["minted_wei"]), lpt(t["capped_wei"]), ""])
    classes.append("")
    body.append(table(["round", "chain round", "fees USDC", "kept USDC", "network's half USDC", "eligible LPT",
                       "minted LPT", "capped LPT", ""], rows, classes))
    for n in nodes:
        body.append(f"<h3>{E(n)}</h3>")
        rows, classes = [], []
        for r in per:
            x = r["nodes"][n]
            no_fees, no_stake = "no fees" if not r["fees"] else None, None
            if x["stake_share"] is None:
                no_stake = "no stake"
            rows.append([r["round"], lpt(x["stake_wei"]), share_said(x["stake_share"], "no stake"),
                         share_said(x["fee_share"], "no fees"), share_said(x["reward_share"], no_fees or no_stake or ""),
                         usdc(x["fees"]), usdc(x["kept"]), usdc(x["cost"]), usdc(x["profit"]), lpt(x["eligible_wei"]),
                         lpt(x["minted_wei"]) + ("" if x["mint_checked"] else " (differs from the calculator)")])
            classes.append("differs" if not x["mint_checked"] else ("drain" if r["drain"] else ""))
        x = t["nodes"][n]
        rows.append(["run", "", share_said(x["stake_share"], "no stake"), share_said(x["fee_share"], "no fees"),
                     "by round only", usdc(x["fees"]), usdc(x["kept"]), usdc(x["cost"]), usdc(x["profit"]),
                     lpt(x["eligible_wei"]), lpt(x["minted_wei"])])
        classes.append("")
        body.append(table(["round", "stake LPT", "stake share", "fee share", "reward share", "fees USDC", "kept USDC",
                           "assumed cost USDC", "profit USDC", "eligible LPT", "minted LPT"], rows, classes))
    body.append('<p class="note">In a run row, a node\'s fee share is its fees over all fees settled in the recorded'
                " rounds, and its stake share its round-start stake summed over the rounds, over all nodes' summed;"
                " its reward share is R-08's for a round, so it is given by round only. A share is \"no fees\" or"
                " \"no stake\" where its round's total is zero. Minted counts only mints the calculator agrees"
                " with.</p>")
    body.append('<p class="note">USDC to the micro-USDC; LPT to three decimals, rounded down, with every figure exact'
                " in wei in the data block of this page; shares in percent to one decimal, rounded down.</p>")
    if f["stand_ins"]:
        body.append("<details><summary>Stand-ins this run lists</summary><ul>"
                    + "".join(f"<li>{E(x)}</li>" for x in f["stand_ins"]) + "</ul></details>")
    return page(title, body, f)


def buyback_section(b: dict, t: dict, way: str = "live") -> str:
    """The buy after the drain: what it bought and burned against what was minted, at what stand-in price.
    A fast run has no chain: its buy is the calculator's buyback case."""
    fast = way == "fast"
    split = b["split_millionths"]
    out = (f" After the drain the run seeded the test pool with {usdc(b['pool_usdc_micro_usdc'])} USDC and"
           f" {lpt(b['pool_lpt_wei'])} LPT, <b>{E(b['price'])} USDC per LPT: a stand-in price</b>, named by the file"
           " and not a market's, so the LPT bought and burned below measure that price as much as the run. The"
           f" Broker held {usdc(b['held_before_micro_usdc'])} USDC of the network's for the buyback.")
    if b["held_before_micro_usdc"] != b["network_micro_usdc"]:
        out += " That is not the network's half of the record's fees."
    if int(b["burned_wei"]):
        out += (f" {'In the calculator' if fast else 'On the chain'}, one buy, one TWAP interval later, spent {usdc(b['usdc_in_micro_usdc'])} USDC and bought"
                f" {lpt(b['lpt_out_wei'])} LPT, of which <b>{lpt(b['burned_wei'])} LPT was burned</b>"
                f" (the burn share is {pct(split['burn'])}, the treasury's {pct(split['treasury'])}, the validators'"
                f" {pct(split['validator'])}), against <b>{lpt(t['minted_wei'])} LPT minted</b> by claims"
                f" ({lpt(t['eligible_wei'])} LPT eligible).")
    else:
        out += " The buy bought nothing: " + ", ".join(E(x["refused"] or "") for x in b["buys"]) + "."
    left = b["held_after_micro_usdc"]
    out += (f" {usdc(left)} USDC of the network's was not spent" + (": a buy takes at most what the slippage bound"
            " allows, one buy a round, and the run makes one." if left else ".") + "</p>")
    rows = [[x["chain_round"], x["refused"] or "bought", "–" if x["usdc_in_micro_usdc"] is None else usdc(x["usdc_in_micro_usdc"]),
             "–" if x["lpt_out_wei"] is None else lpt(x["lpt_out_wei"]), "–" if x["burned_wei"] is None else lpt(x["burned_wei"]),
             "–" if x["max_in_micro_usdc"] is None else usdc(x["max_in_micro_usdc"]),
             "–" if x["twap_x112"] is None else twap_price(x["twap_x112"])] for x in b["buys"]]
    out += table(["chain round", "buy", "USDC in", "LPT bought", "LPT burned", "most USDC the bound allowed",
                  "TWAP, USDC per LPT"], rows)
    if b["check"]:
        out += (f'<p class="bad">The buy above is what the chain showed, and it <b>does not reconcile</b> with the'
                f" calculator's buyback case for the record's tickets and the chain's steps ({E(b['check']['code'])}):"
                f" {E(b['check']['detail'])}.</p>")
    elif fast:
        out += ('<p class="note">The figures above are the calculator\'s buyback case for every ticket the record'
                " settled, then the seed, a poke and the buy in the round after the last: a fast run has no chain.</p>")
    else:
        out += ('<p class="note">The figures above are the chain\'s: the Bought event and the Broker\'s balance. They'
                " are the calculator's buyback case for every ticket the record settled and the chain's steps at"
                " their rounds and times.</p>")
    return out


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
    changed = s.deployment if s is not None else {}
    for line, row in zip(rounds, f["per_round"]):
        o = line["orchestrators"]
        tickets = {n: record.tickets_of(o[n]) for n in o} if all("tickets_micro_usdc" in x for x in o.values()) else None
        calc = figures.round_figures(line["chain_round"], {n: x["fees"] for n, x in o.items()},
                                     {n: int(x["stake_wei"]) for n, x in o.items()}, changed, tickets)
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
        found_buy = record.buyback_differs(s, run, rounds)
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
