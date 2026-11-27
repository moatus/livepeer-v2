"""The world a scenario runs in: what a participant sees, what it may do, and
the interface every way of running implements.

A way of running is a World: view(name) is what that participant sees at
the round's start, apply(act) does one act and says what came of it, and
end_round() ends the round and gives what was read of it. Standard library
only: this module reads no chain, demo or running process, so a world
without a chain is one more implementation of the same interface.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class OfferView:
    price_micro_usdc: int  # what a job settles, P
    capacity: int


@dataclass(frozen=True)
class NodeView:
    offers: dict[str, OfferView]  # by capability, as they stand
    fees_last_round_micro_usdc: int = 0
    stake_wei: int = 0


@dataclass(frozen=True)
class View:
    """What one participant sees at the start of a round: every node as
    anyone could see it, and `me`, the caller's own balances."""
    round: int
    nodes: dict[str, NodeView]
    me: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Job:
    """An app's act: one job of a capability, sent to the node its route
    named (None when no node offers it) at the price the route saw."""
    who: str
    capability: str
    to: str | None
    price_micro_usdc: int


@dataclass(frozen=True)
class RoundRead:
    """What a world read of a round once it ended: the chain round, and per
    node its fees settled in that round and its stake; per app and node what
    it settled in that round. `explorer` is what the explorer showed for the
    same chain round, or None in a world without one."""
    chain_round: int
    fees_micro_usdc: dict[str, int]
    stake_wei: dict[str, int]
    settled_micro_usdc: dict[str, dict[str, int]]
    explorer: dict | None = None


class World(Protocol):
    def view(self, name: str) -> View: ...

    def apply(self, act: Job) -> dict: ...  # the act's line of acts.jsonl, less its round

    def end_round(self) -> RoundRead: ...


def offers_of(scenario) -> dict[str, NodeView]:
    """Every node with the offers its scenario entry gives it, as a world
    that has nothing else to read shows them."""
    return {o.name: NodeView({x.capability: OfferView(x.price_micro_usdc, x.capacity) for x in o.offers})
            for o in scenario.orchestrators}
