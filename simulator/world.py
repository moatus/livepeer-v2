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
    # The stake once every move made so far has counted: transfers arrived,
    # unbonds and bonds counting. What a holder deciding a move reads.
    stake_due_wei: int = 0
    # Its fees in each ended round of the run, oldest first, the last ended
    # round last: what a strategy that reads more than one round sums.
    fees_by_round_micro_usdc: tuple[int, ...] = ()
    # Earning chain rounds whose reward the node may claim now (R-12: fees
    # and stake above zero, in the claim window, not yet claimed), and those
    # it has claimed, oldest first.
    claimable_rounds: tuple[int, ...] = ()
    claimed_rounds: tuple[int, ...] = ()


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


# A holder's or a node's act on stake and rewards, as lp2-stake spells it,
# and its arguments by the record's names, in order. Amounts are
# wei of LPT; rounds are chain rounds.
STAKE_ACTS = {
    "bond": ("node", "amount_wei"),
    "unbond": ("node", "amount_wei"),
    "transfer": ("from", "to", "amount_wei"),
    "rebond": ("node", "amount_wei"),
    "withdraw-unbonded": (),
    "withdraw-parts": ("node", "earned_rounds"),
    "withdraw-fees": ("node", "earned_rounds"),
    "claim": ("node", "earned_round"),
}


@dataclass(frozen=True)
class StakeAct:
    """One act of STAKE_ACTS by `who`: `args` by the names STAKE_ACTS gives,
    nodes by name, amounts as int."""
    who: str
    act: str
    args: dict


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
    # Per node, the LPT its claims run in this round minted (Claimed: paid).
    minted_wei: dict[str, int] = field(default_factory=dict)
    # Per node, the tickets settled in this round, as {gross: count}: what
    # the round's fees are summed from, and what R-03 splits one by one.
    tickets_micro_usdc: dict[str, dict[int, int]] = field(default_factory=dict)


class World(Protocol):
    def view(self, name: str) -> View: ...

    def apply(self, act: Job | StakeAct) -> dict: ...  # what came of the act: outcome, code, and its results

    def end_round(self) -> RoundRead: ...


def offers_of(scenario) -> dict[str, NodeView]:
    """Every node with the offers its scenario entry gives it, as a world
    that has nothing else to read shows them."""
    return {o.name: NodeView({x.capability: OfferView(x.price_micro_usdc, x.capacity) for x in o.offers})
            for o in scenario.orchestrators}


def mined_outcome(succeeded: bool, trace: dict | None, codes: dict[str, str]) -> tuple[str, str | None]:
    """What came of a transaction once mined: ("succeeded", None);
    ("out_of_gas", None) when its receipt failed, its call returned no revert
    data and a call in its trace ran out of gas; else ("refused", code), the
    code the contracts declare for its revert data's selector (`codes`, by
    0x-prefixed selector), or the raw revert data ("0x" when empty) when none
    is known. `trace` is the call tracer's tree of the failed transaction."""
    if succeeded:
        return "succeeded", None
    output = (trace or {}).get("output") or "0x"
    if output == "0x" and any((frame.get("error") or "").lower().startswith("out of gas") for frame in frames(trace or {})):
        return "out_of_gas", None
    return "refused", codes.get(output[:10], output)


def frames(trace: dict):
    """A call trace's frames, the top one first."""
    yield trace
    for call in trace.get("calls") or []:
        yield from frames(call)
