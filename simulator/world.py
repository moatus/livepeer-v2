"""The world a scenario runs in: what a participant sees and what it may do.

Each way of running (fast.py, live.py) gives the round loop (play.py) the
same calls: view(name) is what that participant sees at the round's start,
apply(job) does one job and says what came of it, apply_at_once(jobs) does
jobs sent together and says what came of each, apply_all(acts) does each
participant's acts on stake, and end_round() ends the round and gives what
was read of it. Standard library only: this module reads no chain, demo or
running process.
"""
from __future__ import annotations

from dataclasses import dataclass, field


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
    # Its reward cut and fee share as they stand: the last set, which counts
    # from the round after it was set (R-24), else the defaults.
    cut_millionths: int = 0
    fee_share_millionths: int = 10**6
    # What a validator observes (a stand-in, formats/README.md "Validators"):
    # in each ended round of the run, oldest first, the jobs the apps sent
    # to the node and how many of them it failed, as the apps recorded them
    # (a refusal for lack of capacity is not a failure: Tally).
    jobs_sent_by_round: tuple[int, ...] = ()
    jobs_failed_by_round: tuple[int, ...] = ()
    # Its score in each ended round of the run, oldest first, as read at the
    # round's end: 10^6 in a file without validators (R-11). What a claim
    # made now would be paid at, as far as anyone can see before the round's votes.
    scores_by_round_millionths: tuple[int, ...] = ()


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
    named (None when no node offers it) at the price the route saw. A
    gateway app's job is one step of a task, numbered from 1; any other
    app's is step 0."""
    who: str
    capability: str
    to: str | None
    price_micro_usdc: int
    step: int = 0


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
    # The validator role's acts (R-11, R-13): its own node's opt-in, and its
    # vote of a score on a target node.
    "opt-in": ("node",),
    "vote": ("node", "target", "score"),
}
# A node's operator's acts on its entry and terms, as lp2-stake spells them
# (R-01, R-24), and on its offers: `offer` and `withdraw-offer` are the
# simulator's own names for a runner that registers with the node by
# heartbeat at a price, and for that runner's leaving.
OPERATOR_ACTS = {
    "register": (),
    "set-cut": ("node", "cut_millionths"),
    "set-fee-share": ("node", "kept_millionths"),
    "offer": ("capability", "price_micro_usdc", "capacity"),
    "withdraw-offer": ("capability",),
}
OFFER_ACTS = ("offer", "withdraw-offer")
# An operator's sale of its whole LPT (`lpt_wei`) at the file's stated price:
# the simulator's own, no pool trade and no ledger step, made at the market step.
SELL = "sell"
# Why leave_when_short took an act: its claims and withdrawals fall due, it
# holds LPT, or its cash runs short.
REASONS = ("due", "holds_lpt", "short")
ACTS = {**STAKE_ACTS, **OPERATOR_ACTS}
VALIDATOR_ACTS = ("opt-in", "vote")
# A node's address on the Registry (R-01): published while the node has an
# offer in force, cleared once it has none. Not decided by a strategy: each
# follows from the node's entry and its acts on offers (addressing).
ADDRESS_ACTS = ("publish", "clear")


def addressing(published: set[str], offers: dict[str, dict], order: list[str]) -> list[tuple[str, str]]:
    """Each node whose address changes now, in `order`, with its act: a node
    with an offer in force and no address publishes one, a node with an
    address and no offer in force clears it."""
    out = []
    for n in order:
        if offers.get(n) and n not in published:
            out.append((n, "publish"))
        elif not offers.get(n) and n in published:
            out.append((n, "clear"))
    return out


@dataclass(frozen=True)
class StakeAct:
    """One act of ACTS by `who` (on stake, rewards, a node's terms or its
    offers), or a SELL: `args` by the names ACTS gives, nodes by name,
    amounts as int. `reason` is why a strategy that says so took it."""
    who: str
    act: str
    args: dict
    reason: str | None = None


@dataclass(frozen=True)
class RoundRead:
    """What a world read of a round once it ended: the chain round, and per
    node its fees settled in that round and its stake; per app and node what
    it settled in that round. `explorer` is what the explorer showed for the
    same chain round, or None: in a world without one, and live, where the
    figures are read a round later and given by the world's explored()."""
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
    # With buys on schedule, the round's market step: the round line's `market`.
    market: dict | None = None
    # Per node, its offers in force once the round's acts are done, by
    # capability: (price, capacity). None in a world that does not read them.
    offers: dict[str, dict[str, tuple[int, int]]] | None = None
    # In a file with validators: each node's score as read at the round's
    # end, the round's members (by name, in byte order), and R-10's two
    # amounts for the round with each member's pay (R-14), read once minted:
    # {"validators_wei": int, "treasury_wei": int, "paid_wei": {member: int}}.
    scores: dict[str, int] | None = None
    members: list[str] | None = None
    validator_pay: dict | None = None
    # Per node whose entry gives cash_micro_usdc: what its payout was paid in
    # the round's redemptions, {"received": micro-USDC}, and its LPT on hand at
    # the round's end, {"lpt_wei": the ledger's balance less all it has sold}.
    cash: dict[str, dict[str, int]] | None = None


class Tally:
    """What a validator observes, kept by a world from its own job outcomes:
    per node, the jobs sent to it in each ended round and how many it failed.
    A job the node refused for lack of capacity, before any payment, is sent
    but not failed: a validator scores the service a node took on, and where
    to send what a full node cannot take is the app's choice."""

    def __init__(self, nodes):
        self.sent = {n: [] for n in nodes}
        self.failed = {n: [] for n in nodes}
        self.now: dict[str, list[int]] = {}

    def job(self, node: str | None, done: dict) -> None:
        if node is not None:
            counts = self.now.setdefault(node, [0, 0])
            counts[0] += 1
            counts[1] += done["outcome"] != "succeeded" and done["code"] != "no_capacity"

    def end_round(self) -> None:
        for n in self.sent:
            sent, failed = self.now.get(n, (0, 0))
            self.sent[n].append(sent)
            self.failed[n].append(failed)
        self.now = {}

    def of(self, node: str) -> tuple[tuple[int, ...], tuple[int, ...]]:
        return tuple(self.sent[node]), tuple(self.failed[node])


def fails(scenario, node: str, round_: int, job: int) -> bool:
    """Whether the node's job-th job of the file's round fails: draw
    `fail/<job>` of the node and the round, mod 10^6, below its fail_millionths."""
    o = next(o for o in scenario.orchestrators if o.name == node)
    return bool(o.fail_millionths) and scenario.draw(node, round_, f"fail/{job}") % 10**6 < o.fail_millionths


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
