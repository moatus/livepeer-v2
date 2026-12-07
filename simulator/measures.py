"""Measures of one run: each a small function of a run folder as the record's
own reader reads it (record.read), all kept here in one registry, MEASURES,
so that a new measure is added in one place.

A measure reads the round lines of the file's rounds, 1 to its `rounds`:
the drain after them sends nothing, and is not counted. Each gives its
figures by round and one or more figures for the run, every one a share
of 1, as an exact fraction. simulator/sweep shows them; any other program
may import them.

- capital_used: the share of the nodes' emission the network earns, each
  round the sum over nodes of min(fee share, stake share), from the round
  line's fee_share_millionths and stake_share_millionths (a node with a null
  share counts 0); `capital_used` is its mean over the rounds.
- largest_stake_share: each round the largest stake_share_millionths of any
  node; `largest_stake_share_max` is its largest over the rounds,
  `largest_stake_share_end` its value in the last round.
- reward_share: one node's share of its possible reward, `reward_share`.
  Earned is the node's eligible_wei summed over the rounds: its reward at a
  full score for each round's fees and stake as the calculator gives it,
  whenever or whether it claims. Possible is, summed the same way, its stake
  share (its stake_wei over the round's stake_wei) of the nodes' emission,
  which is the round's capped_wei plus every node's eligible_wei: the nodes'
  part of the round's ceiling, as the calculator gives it. Its by-round
  figure is each round's earned over possible. It measures a named node, so
  it is given one.
- fee_reward_share: one node's share of the reward its fees could carry,
  `fee_reward_share`. Earned is reward_share's. Possible is, summed the
  same way, its share of the round's settled fees (its `fees` over every
  node's) of the nodes' emission, as reward_share takes it: a round with
  no fees adds nothing to it. So a node whose stake caps its reward
  earns less than 1 of it, however small its stake share, where
  reward_share would give it 1 on its own bond alone. Its by-round figure
  is each round's earned over possible. It is given a node too.

A window, `window=(a, b)` to measured(), cuts the rounds to a to b before
any measure is taken; simulator/sweep's --from-round and --to-round give
it. read() is the record's full reader; read_rounds() reads only the
scenario, run.json and the round lines, each checked as record.read
checks it, which is all these measures read.

FIGURES is the scorecard's registry (studies/formats/README.md, "The
scorecard"): one entry per figure a study gives every cell, each a whole
amount, a share floored to millionths, a count or a word, read from the
record through the same reader and from report.py's accounts and owners.
None does a rule's arithmetic: the rule figures are the record's, checked
against the calculator when it was reconciled. Three of them are the
measures above, floored. MEASURES stays the sweep's.
"""
from __future__ import annotations

import dataclasses
import json
import math
from fractions import Fraction
from pathlib import Path
from typing import Callable

import record
import report
import scenario

MILLION = 10**6


class MeasureError(Exception):
    """A measure that cannot be taken of this run, or asked for wrongly."""


@dataclasses.dataclass(frozen=True)
class Run:
    """One run as its record's reader reads it, its round lines the file's rounds alone."""
    folder: Path
    s: scenario.Scenario
    run: dict
    rounds: list[dict]
    acts: list[dict] = dataclasses.field(default_factory=list, repr=False)
    lines: list[dict] = dataclasses.field(default_factory=list, repr=False)  # every round line, the drain's too
    memo: dict = dataclasses.field(default_factory=dict, compare=False, repr=False)  # what figures share


@dataclasses.dataclass(frozen=True)
class Measure:
    name: str
    says: str  # what it measures, in a few words, for a table's heading
    figures: tuple[str, ...]  # the run's figures it gives, each a share of 1
    of: Callable[[Run, str | None], dict]  # {"by_round": [Fraction | None], <figure>: Fraction | None}
    needs_node: bool = False


def capital_used(r: Run, _node: str | None) -> dict:
    by_round = [Fraction(sum(min(o["fee_share_millionths"] or 0, o["stake_share_millionths"] or 0)
                             for o in line["orchestrators"].values()), MILLION) for line in r.rounds]
    return {"by_round": by_round, "capital_used": sum(by_round) / len(by_round) if by_round else None}


def largest_stake_share(r: Run, _node: str | None) -> dict:
    by_round = [Fraction(max((o["stake_share_millionths"] or 0 for o in line["orchestrators"].values()), default=0),
                         MILLION) for line in r.rounds]
    return {"by_round": by_round, "largest_stake_share_max": max(by_round, default=None),
            "largest_stake_share_end": by_round[-1] if by_round else None}


def reward_share(r: Run, node: str | None) -> dict:
    if node is None:
        raise MeasureError("reward_share measures one node: name it (--node <name>)")
    if node not in r.run["orchestrators"]:
        raise MeasureError(f"reward_share: {node} is not a node of {r.s.name}")
    earned_by, possible_by = [], []
    for line in r.rounds:
        nodes = line["orchestrators"]
        emission = int(line["capped_wei"]) + sum(int(o["eligible_wei"]) for o in nodes.values())
        total = int(line["stake_wei"])
        earned_by.append(int(nodes[node]["eligible_wei"]))
        possible_by.append(Fraction(emission * int(nodes[node]["stake_wei"]), total) if total else Fraction(0))
    possible = sum(possible_by)
    return {"by_round": [Fraction(e) / p if p else None for e, p in zip(earned_by, possible_by)],
            "reward_share": Fraction(sum(earned_by)) / possible if possible else None}


def fee_reward_share(r: Run, node: str | None) -> dict:
    if node is None:
        raise MeasureError("fee_reward_share measures one node: name it (--node <name>)")
    if node not in r.run["orchestrators"]:
        raise MeasureError(f"fee_reward_share: {node} is not a node of {r.s.name}")
    earned_by, possible_by = [], []
    for line in r.rounds:
        nodes = line["orchestrators"]
        emission = int(line["capped_wei"]) + sum(int(o["eligible_wei"]) for o in nodes.values())
        fees = sum(o["fees"] for o in nodes.values())
        earned_by.append(int(nodes[node]["eligible_wei"]))
        possible_by.append(Fraction(emission * nodes[node]["fees"], fees) if fees else Fraction(0))
    possible = sum(possible_by)
    return {"by_round": [Fraction(e) / p if p else None for e, p in zip(earned_by, possible_by)],
            "fee_reward_share": Fraction(sum(earned_by)) / possible if possible else None}


MEASURES = {m.name: m for m in (
    Measure("capital_used", "the share of the nodes' emission the network earns", ("capital_used",), capital_used),
    Measure("largest_stake_share", "the largest node's share of stake",
            ("largest_stake_share_max", "largest_stake_share_end"), largest_stake_share),
    Measure("reward_share", "the node's share of its possible reward", ("reward_share",), reward_share,
            needs_node=True),
    Measure("fee_reward_share", "the node's share of the reward its fee share could carry", ("fee_reward_share",),
            fee_reward_share, needs_node=True),
)}


def read(folder: Path) -> Run:
    """A run folder, by the record's own reader, cut to the file's rounds."""
    s, run, acts, rounds = record.read(Path(folder))
    return Run(Path(folder), s, run, [line for line in rounds if line["round"] <= s.rounds], acts, rounds)


def read_rounds(folder: Path) -> Run:
    """A run folder's scenario, run.json and round lines, each checked
    against the format as record.read checks it, cut to the file's rounds:
    no act is read, nor the round lines' sums against the acts. The lines
    must be the rounds from 1, in order, and a run that ended must hold
    every round of its file, or RecordError."""
    folder = Path(folder)
    s = scenario.read(folder / "scenario.toml")
    try:
        run = json.loads((folder / "run.json").read_text())
    except (OSError, ValueError) as error:
        raise record.RecordError(f"{folder / 'run.json'}: {error}") from None
    record.check_run(run)
    lines = record.read_lines(folder / "rounds.jsonl")
    for line in lines:
        record.check_round(line)
    # In place of reconciliation, which reads the acts: the lines are the rounds from 1, in order, and a run
    # that ended (not INCOMPLETE) holds every round of its file.
    for i, line in enumerate(lines, 1):
        if line["round"] != i:
            raise record.RecordError(f"{folder / 'rounds.jsonl'}: line {i} is round {line['round']}: the lines are the"
                                     " rounds from 1, in order")
    if run["outcome"]["code"] != record.INCOMPLETE and len(lines) < s.rounds:
        raise record.RecordError(f"{folder / 'rounds.jsonl'}: the run ended {run['outcome']['code']} with lines to round"
                                 f" {len(lines)} of the file's {s.rounds}")
    return Run(folder, s, run, [line for line in lines if line["round"] <= s.rounds], [], lines)


def measured(folder: Path | Run, names: list[str] | None = None, node: str | None = None,
             window: tuple[int, int] | None = None) -> dict[str, dict]:
    """Each named measure of one run (every one by default), by name, over
    the rounds of `window`, a to b, when given. A record the reader refuses
    raises record.RecordError or scenario.ScenarioError; a measure that
    cannot be taken, MeasureError."""
    r = folder if isinstance(folder, Run) else read(folder)
    if window is not None:
        r = dataclasses.replace(r, rounds=[line for line in r.rounds if window[0] <= line["round"] <= window[1]])
    out = {}
    for name in names if names is not None else list(MEASURES):
        if name not in MEASURES:
            raise MeasureError(f"no measure is named {name}: there are {', '.join(MEASURES)}")
        out[name] = MEASURES[name].of(r, node)
    return out


def shown(x: Fraction | None) -> str:
    """A share as the tables write it: six decimals, or nothing."""
    return "" if x is None else f"{float(x):.6f}"


# --- the scorecard's figures -------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class Null:
    """A figure the cell does not have: `not_applicable` (the cast has no such
    thing) or `missing` (the record cannot say), and why, in words."""
    why: str
    note: str


NOT_APPLICABLE, MISSING = "not_applicable", "missing"


@dataclasses.dataclass(frozen=True)
class Figure:
    """One figure of the scorecard: its key, its unit, whether it is read (a
    field of the record, or a sum of one) or derived (several fields under
    an assumption), what it is read from, and how. `of` gives the figure:
    an int (a wei amount as an int too), a word, a Null, or, for a figure
    given by owner, {owner: figure}."""
    key: str
    unit: str
    how: str
    reads: str
    of: Callable[[Run], object]
    assumes: str | None = None
    rows: str | None = None  # "owner" for a figure given by owner


def no_stake(r: Run) -> list[str] | Null:
    """The nodes whose stake_wei is 0 in every round line."""
    nodes = [n for n in r.lines[0]["orchestrators"] if all(int(line["orchestrators"][n]["stake_wei"]) == 0
                                                             for line in r.lines)] if r.lines else []
    return nodes or Null(NOT_APPLICABLE, "no node has no stake in every round")


def summed(field: str) -> Callable[[Run], int | Null]:
    def of(r: Run) -> int | Null:
        nodes = no_stake(r)
        if isinstance(nodes, Null):
            return nodes
        return sum(int(line["orchestrators"][n][field]) for line in r.lines for n in nodes)
    return of


def no_stake_jobs(r: Run) -> int | Null:
    nodes = no_stake(r)
    if isinstance(nodes, Null):
        return nodes
    return sum(1 for a in record.jobs_of(r.acts) if a["to"] in nodes and a["outcome"] == "succeeded")


def no_stake_reward(r: Run) -> str | Null:
    nodes = no_stake(r)
    if isinstance(nodes, Null):
        return nodes
    if any(a["act"] == "claim" and a["outcome"] == "succeeded" and a["node"] in nodes for a in r.acts):
        return "claimed"
    if any(int(line["orchestrators"][n]["eligible_wei"]) > 0 for line in r.lines for n in nodes):
        return "earned_not_claimed"
    return "none_earned"


def reward_delay(r: Run) -> int:
    return r.s.in_force(1).get("reward_delay_rounds") or scenario.rulebook_parameters()["reward_delay_rounds"]


def cash(last: Callable[[Run], int]) -> Callable[[Run], int | Null]:
    """The least starting cash that never runs out, over the file's rounds up
    to last(r): in each round a node pays what its switches cost first, then
    each succeeded job's cost (the file's, for its capability) before it and
    receives the job's part of the round's kept after it, parted by the jobs'
    booked prices; a round's kept with no job of the node comes at its end.
    The most any one node with no stake needs, rounded up."""
    def of(r: Run) -> int | Null:
        nodes = no_stake(r)
        if isinstance(nodes, Null):
            return nodes
        end, jobs = last(r), record.jobs_of(r.acts)
        most = Fraction(0)
        for n in nodes:
            o = next(x for x in r.s.orchestrators if x.name == n)
            costs = {x.capability: x.cost_micro_usdc for x in o.offers + o.may_offer}
            held, need = Fraction(0), Fraction(0)
            for line in r.lines:
                if line["round"] > end:
                    break
                mine = [a for a in jobs if a["round"] == line["round"] and a["to"] == n and a["outcome"] == "succeeded"]
                node = line["orchestrators"][n]
                held -= node["cost"] - sum(costs[a["capability"]] for a in mine)  # its switches
                need = max(need, -held)
                booked = sum(a["booked_micro_usdc"] for a in mine)
                for a in mine:
                    held -= costs[a["capability"]]
                    need = max(need, -held)
                    held += Fraction(node["kept"] * a["booked_micro_usdc"], booked) if booked else 0
                if not mine or not booked:
                    held += node["kept"]
            most = max(most, need)
        return math.ceil(most)
    return of


CASH_ASSUMES = ("each job's cost, the file's for its capability, is paid before the job and a switch's at its round's"
                " start; the job's part of its round's kept, by its booked price, is received after it; nothing else"
                " is spent or received; the most any one node with no stake needs, rounded up to a whole micro-USDC")


def minted(r: Run) -> int:
    return sum(int(o["minted_wei"]) for line in r.lines for o in line["orchestrators"].values()) + sum(
        int(line["validator_pay"]["validators_wei"]) + int(line["validator_pay"]["treasury_wei"])
        for line in r.lines if line.get("validator_pay"))


def burned(r: Run) -> int:
    return sum(int(b["burned_wei"]) for b in bought(r))


def bought(r: Run) -> list[dict]:
    return [x["bought"] for x in (r.run.get("buyback") or {}).get("steps", []) if x["action"] == "buy" and x["bought"]]


def buy(of: Callable[[Run], int]) -> Callable[[Run], int | Null]:
    def figure(r: Run) -> int | Null:
        if r.s.buyback is None:
            return Null(NOT_APPLICABLE, "the scenario has no [buyback]")
        return of(r)
    return figure


def bonded(r: Run) -> int:
    """LPT bought and bonded: each buy's credited bonded_wei, summed over its
    nodes; none under the rulebook, whose buys hold no such field."""
    return sum(int(wei) for x in (r.run.get("buyback") or {}).get("steps", []) if x["action"] == "buy"
               for wei in ((x.get("credited") or {}).get(record.BONDED) or {}).values())


def millionths(measure: str, figure: str) -> Callable[[Run], int | Null]:
    def of(r: Run) -> int | Null:
        x = MEASURES[measure].of(r, None)[figure]
        return Null(MISSING, f"the run has no rounds to take {figure} over") if x is None else math.floor(x * MILLION)
    return of


def accounts(r: Run) -> dict | Null:
    """report.py's accounts of the run, once per run."""
    if "accounts" not in r.memo:
        every, why = report.accounts(r.s, r.acts, r.lines, record.credited_buys(r.run))
        r.memo["accounts"] = every if every is not None else Null(MISSING, f"the accounts cannot be had: {why}")
    return r.memo["accounts"]


KINDS = {"apps": "app", "operators": "orchestrator", "delegators": "delegator"}  # report.py's account kinds


def kind_usdc(kind: str) -> Callable[[Run], int | Null]:
    """USDC net of a kind: an app's settled, paid out; a node's kept less its
    assumed cost; every holder's fee parts."""
    def of(r: Run) -> int | Null:
        every = accounts(r)
        if isinstance(every, Null):
            return every
        rows = [x for x in every.values() if x["kind"] == KINDS[kind]]
        return sum(x.get("usdc_kept", 0) + x.get("usdc_fee_parts", 0) - x.get("usdc_paid", 0) - x.get("cost", 0)
                   for x in rows)
    return of


def kind_lpt(kind: str) -> Callable[[Run], int | Null]:
    def of(r: Run) -> int | Null:
        every = accounts(r)
        if isinstance(every, Null):
            return every
        return sum(int(x.get("lpt_wei", 0)) for x in every.values() if x["kind"] == KINDS[kind])
    return of


def unallocated(r: Run) -> int | Null:
    """Minted LPT no kind holds. The kinds' LPT also holds bought LPT, which
    was never minted: a candidate's bonds, read apart and left out; and the
    pots' share of a buy (R-28), which the holders' parts hold together with
    minted LPT, so a run whose buys credited the pots has no such figure."""
    every = accounts(r)
    if isinstance(every, Null):
        return every
    if any(int(x["credited"][k]) for x in (r.run.get("buyback") or {}).get("steps", []) if x["action"] == "buy" and x.get("credited")
           for k in ("nodes_wei", "validators_wei")):
        return Null(MISSING, "the buys credited LPT to the nodes' and validators' pots, which the holders' parts hold"
                    " together with minted LPT")
    return minted(r) - (sum(int(x.get("lpt_wei", 0)) for x in every.values()) - bonded(r))


def owners(field: str) -> Callable[[Run], dict | Null]:
    def of(r: Run) -> dict | Null:
        if not any(x.owner for x in (*r.s.orchestrators, *r.s.apps, *r.s.delegators)):
            return Null(NOT_APPLICABLE, "the scenario names no owner")
        every = accounts(r)
        if isinstance(every, Null):
            return every
        return {o["owner"]: int(o[field]) for o in report.owners_of(r.s, every)}
    return of


def missing(note: str) -> Callable[[Run], Null]:
    return lambda r: Null(MISSING, note)


SELF_PAY = ("nothing reads it yet: a self-payment is run as a variant whose scenario states the amount, the owner, the"
            " cost and the rounds, and an entry here reads that run")
KIND_FROM = "report.py's accounts: settled, kept less cost, fee parts, minted parts"

FIGURES = {f.key: f for f in (
    Figure("no_stake.jobs", "count", "read", "succeeded job lines to the nodes with no stake", no_stake_jobs),
    Figure("no_stake.fees_micro_usdc", "micro_usdc", "read", "those nodes' fees", summed("fees")),
    Figure("no_stake.kept_micro_usdc", "micro_usdc", "read", "those nodes' kept", summed("kept")),
    Figure("no_stake.cost_micro_usdc", "micro_usdc", "read", "those nodes' cost, the file's, assumed", summed("cost")),
    Figure("no_stake.reward", "word", "read", "those nodes' claims and eligible_wei: claimed, earned_not_claimed or"
           " none_earned", no_stake_reward),
    Figure("no_stake.cash_run_micro_usdc", "micro_usdc", "derived", "those nodes' jobs, cost and kept, over the"
           " file's rounds", cash(lambda r: r.s.rounds), CASH_ASSUMES),
    Figure("no_stake.cash_to_delay_micro_usdc", "micro_usdc", "derived", "those nodes' jobs, cost and kept, over the"
           " file's first reward_delay_rounds", cash(reward_delay), CASH_ASSUMES),
    Figure("minted_wei", "wei", "read", "the nodes' minted_wei and the rounds' validator_pay", minted),
    Figure("burned_wei", "wei", "read", "the buys' burned_wei", burned),
    Figure("net_wei", "wei", "read", "minted_wei less burned_wei", lambda r: minted(r) - burned(r)),
    Figure("earned_unminted_wei", "wei", "read", "the nodes' eligible_wei less their minted_wei",
           lambda r: sum(int(o["eligible_wei"]) - int(o["minted_wei"]) for line in r.lines
                         for o in line["orchestrators"].values())),
    Figure("buy.usdc_micro_usdc", "micro_usdc", "read", "run.json's buyback: what the buys spent",
           buy(lambda r: sum(b["usdc_in_micro_usdc"] for b in bought(r)))),
    Figure("buy.lpt_wei", "wei", "read", "run.json's buyback: what the buys bought",
           buy(lambda r: sum(int(b["lpt_out_wei"]) for b in bought(r)))),
    Figure("buy.held_after_micro_usdc", "micro_usdc", "read", "run.json's buyback: the network's USDC held after",
           buy(lambda r: (r.run.get("buyback") or {}).get("held_after_micro_usdc", 0))),
    Figure("buy.bonded_wei", "wei", "read", "LPT bought and bonded: 0 under the rulebook", buy(bonded)),
    Figure("buy.free_wei", "wei", "read", "bought less burned less bonded",
           buy(lambda r: sum(int(b["lpt_out_wei"]) for b in bought(r)) - burned(r) - bonded(r))),
    Figure("capital_used_millionths", "millionths", "read", "the sweep's capital_used, floored",
           millionths("capital_used", "capital_used")),
    Figure("largest_stake_share_end_millionths", "millionths", "read", "the sweep's largest_stake_share_end, floored",
           millionths("largest_stake_share", "largest_stake_share_end")),
    Figure("largest_stake_share_max_millionths", "millionths", "read", "the sweep's largest_stake_share_max, floored",
           millionths("largest_stake_share", "largest_stake_share_max")),
    *(Figure(f"kinds.{k}.{unit}", "wei" if unit == "lpt_wei" else "micro_usdc", "read",
             KIND_FROM, (kind_lpt if unit == "lpt_wei" else kind_usdc)(k))
      for k in KINDS for unit in ("usdc_micro_usdc", "lpt_wei")),
    Figure("kinds.unallocated_wei", "wei", "read", "minted LPT no kind holds, by report.py's accounts", unallocated),
    Figure("owners.usdc_micro_usdc", "micro_usdc", "read", "report.py's owners: each owner's net USDC",
           owners("usdc_net"), rows="owner"),
    Figure("owners.lpt_wei", "wei", "read", "report.py's owners: each owner's LPT", owners("lpt_wei"), rows="owner"),
    Figure("self_pay.break_even_micro_usdc_per_lpt", "micro_usdc", "read", "nothing yet", missing(SELF_PAY)),
    Figure("self_pay.k_millionths", "millionths", "read", "nothing yet", missing(SELF_PAY)),
)}


def scored(folder: Path | Run) -> dict[str, object]:
    """Every figure of FIGURES for one run, by key, in the registry's order."""
    r = folder if isinstance(folder, Run) else read(folder)
    return {key: f.of(r) for key, f in FIGURES.items()}
