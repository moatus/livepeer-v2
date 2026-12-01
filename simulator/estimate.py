"""About how long a live run of a scenario takes, from the file alone, in
five-minute bands: what `simulator/run` says before a live run starts, and
what `simulator/run <file> --estimate` prints as one JSON object for any
other program that asks. A figure within 0.6 minutes of a band's edge is
said as that edge ("about 15 minutes"), since measured runs fell that far
either side of their figure.

Standard library only: it reads the scenario and nothing else.

A live run is its setup, then each round at the chain's pace, then the
drain. The constants are measured, not derived: they were fitted to the
wall-clock times of kept live runs, from 2 nodes and 2 apps to 64 nodes, 100
apps and 500 delegators, on one machine with the node already built.

- Setup is a fixed part (building our programs, the chain, the contracts,
  starting every process, waiting for the chain round the file's round 1
  is, and the end of the run after the drain) and a part that grows with
  what is funded at the start: each app funds each starting node, and each
  delegator bonds.
- A round is 50 one-second blocks and the work in it, about 51 s whatever
  the cast (measured up to 32 nodes, 48 apps and 320 delegators).
- The drain is counted as one round. A run whose apps still have unsettled
  tickets after it takes a second, about a minute more.
- A stopped keeper's late blocks lengthen its round by one second each.

Not counted: fetching and building the node and the upstream parts the first
time on a machine, and downloading the model for a gateway app.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import scenario

FIXED_SECONDS = 125  # setup's fixed part and the run's end
FUNDED_SECONDS = 0.11  # each app-node pair funded and each delegator bonded at the start
ROUND_SECONDS = 51  # one round of 50 one-second blocks and its work
DRAIN_ROUNDS = 1  # the drain, counted as its usual one round
BAND_MINUTES = 5
# Warm runs were measured within 0.6 minutes of their figure, either side, so
# a figure closer than that to a band's edge is said as the edge, not as
# either band; "about" the edge then means within a minute of it.
NEAR_EDGE_MINUTES = 0.6
ABOUT_MINUTES = 1


@dataclass(frozen=True)
class Estimate:
    minutes: float
    low: int  # the band, in whole minutes: low <= minutes < high
    high: int
    edge: int | None  # the band's edge the figure is near, said in place of the band, or None
    setup_seconds: float
    rounds: int  # the file's rounds and the drain
    pairs: int  # app-node pairs funded at the start
    delegators: int

    @property
    def said(self) -> str:
        if self.edge is not None:
            return f"about {self.edge} minutes" if self.edge < 60 else f"about {clock(self.edge)}"
        if self.high <= BAND_MINUTES:
            return f"under {BAND_MINUTES} minutes"
        if self.high <= 60:
            return f"about {self.low} to {self.high} minutes"
        return f"about {clock(self.low)} to {clock(self.high)}"

    def line(self) -> str:
        """The console's line before a live run starts."""
        setup = f"setup about {max(1, round(self.setup_seconds / 60))} min"
        funded = f" for {self.pairs} app-node pair(s)" + (f" and {self.delegators} delegator(s)" if self.delegators else "")
        return (f"{self.said}; {setup}{funded}, then {self.rounds} rounds with the drain"
                f" at about {ROUND_SECONDS} s each")

    def as_json(self, name: str) -> dict:
        return {"scenario": name, "said": self.said, "band_minutes": [self.low, self.high],
                "edge_minutes": self.edge, "minutes": round(self.minutes, 1), "setup_seconds": round(self.setup_seconds),
                "rounds": self.rounds, "round_seconds": ROUND_SECONDS, "pairs": self.pairs,
                "delegators": self.delegators}


def clock(minutes: int) -> str:
    if minutes < 60:
        return f"{minutes} min"
    h, m = divmod(minutes, 60)
    return f"{h} h" + (f" {m} min" if m else "")


def live(s: scenario.Scenario) -> Estimate:
    starting = sum(1 for o in s.orchestrators if o.enter_round == 1)
    pairs = len(s.apps) * starting
    setup = FIXED_SECONDS + FUNDED_SECONDS * (pairs + len(s.delegators))
    rounds = s.rounds + DRAIN_ROUNDS
    late = sum(f.late_blocks for f in s.faults if f.service == scenario.KEEPER_SERVICE)
    minutes = (setup + rounds * ROUND_SECONDS + late) / 60
    low = math.floor(minutes / BAND_MINUTES) * BAND_MINUTES
    edge = BAND_MINUTES * round(minutes / BAND_MINUTES)
    near = edge if edge and abs(minutes - edge) < NEAR_EDGE_MINUTES else None
    return Estimate(minutes, low, low + BAND_MINUTES, near, setup, rounds, pairs, len(s.delegators))


def holds(e: Estimate, measured_minutes: float) -> bool:
    """What was said holds a measured time: inside the band, or within a
    minute of the edge it named."""
    if e.edge is not None:
        return abs(measured_minutes - e.edge) <= ABOUT_MINUTES
    return e.low <= measured_minutes < e.high
