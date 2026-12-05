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
"""
from __future__ import annotations

import dataclasses
from fractions import Fraction
from pathlib import Path
from typing import Callable

import record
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


MEASURES = {m.name: m for m in (
    Measure("capital_used", "the share of the nodes' emission the network earns", ("capital_used",), capital_used),
    Measure("largest_stake_share", "the largest node's share of stake",
            ("largest_stake_share_max", "largest_stake_share_end"), largest_stake_share),
    Measure("reward_share", "the node's share of its possible reward", ("reward_share",), reward_share,
            needs_node=True),
)}


def read(folder: Path) -> Run:
    """A run folder, by the record's own reader, cut to the file's rounds."""
    s, run, _acts, rounds = record.read(Path(folder))
    return Run(Path(folder), s, run, [line for line in rounds if line["round"] <= s.rounds])


def measured(folder: Path | Run, names: list[str] | None = None, node: str | None = None) -> dict[str, dict]:
    """Each named measure of one run (every one by default), by name. A
    record the reader refuses raises record.RecordError or
    scenario.ScenarioError; a measure that cannot be taken, MeasureError."""
    r = folder if isinstance(folder, Run) else read(folder)
    out = {}
    for name in names if names is not None else list(MEASURES):
        if name not in MEASURES:
            raise MeasureError(f"no measure is named {name}: there are {', '.join(MEASURES)}")
        out[name] = MEASURES[name].of(r, node)
    return out


def shown(x: Fraction | None) -> str:
    """A share as the tables write it: six decimals, or nothing."""
    return "" if x is None else f"{float(x):.6f}"
