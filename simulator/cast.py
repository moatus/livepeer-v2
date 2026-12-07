"""Scenario text for a cast written from a few numbers, shared by
simulator/cast-network and simulator/cast-capital-used.

Each cast is nodes that each serve one capability of their own, paid by one
app of their own a fixed number of jobs a round, so a node's fees are
exactly its share of the round's fees, every round. A node earning nothing
offers `idle`, which no app asks for. Prices are whole faces of 10,000
micro-USDC (a cent), 1 to 100 faces a job. Each node's stake is its own
bond plus the stake of its holders: three holders a node by default, one
entry that moves and one that holds, and for the network cast the largest wallets,
each an actor of its own (`owner`).

What a delegator study varies are the arguments the two commands share
(Holders): the share of each holding that is active, the active holders'
strategy and the rounds it reads, the unbonding wait, rounds and seed; the
active holders' three choices (formats/README.md, "A delegator's
choices"), each written into every active entry only when given; and the
holders a pooled entry is split among (3 by default), so that a look once
in n rounds is staggered across an entry's members. With fewer holders
than n, the pooled entries that look are staggered too: of the E written,
the k-th gives look_offset_rounds floor((k - 1) x n / E), so the entries
look in different rounds of each n (pooled); with as many holders as n or
more, none gives an offset, and a wallet's entry never does. Inactive stake holds. Every value is whole: a
holding's active part is floor(holding x share), and what its equal
holders cannot split goes to the node's own bond.

Conditions on demand (Conditions) are written as `demand_from` steps on the
apps that pay the nodes, with a comment line saying what was asked; with
none, an app has no steps. A node's share of a round's fees is its app's
jobs at its price over the round's total, and a price is fixed, so its fees
move in whole jobs: each round's jobs are the nearest whole number to that
round's exact target, worked from the start each round, so no rounding
carries from one round to the next. Where that misses a share asked by more
than half a job of the dearest node asked over the round's total, a node's
jobs may be the other whole number next to its target, where that brings
the share asked nearer (whole_jobs). Each share asked is written within
SHARE_TOLERANCE, 0.01 of all fees (about one job at a dollar a job in
casts of about 100 USDC a round), in every round, or the command refuses
it (64); the file says the largest miss it holds. A node is sent at most
its capacity, CAPACITY jobs a round: a condition that needs more, at a
price too low for the share asked, is refused (64).

- ramp: a node's share of all fees moves in even steps from its share in
  the ramp's first round (round 1 by default) to the share asked, reached
  after the rounds asked, and holds there. The round's total is held: the
  others' fees take up the rest in proportion to what they were. A node
  paid nothing is given work of its own at the price that pays the share
  asked in whole cents (work). `newcomer` names a node not in the cast,
  which enters (`enter_round`) the round after the ramp's first, bonding,
  as its own, the least stake of any node in the cast: no holder starts
  on it, since a starting bond is on a node there from round 1.
- shock: a node's fees fall by the share asked from the round asked on,
  and the others' stay as they were, so the round's total falls with it:
  the fees lost leave the network. Its share asked is
  s (1 - x) / (1 - s x), of its share s before and the loss x.
  A loss of all the fees of the one node paid leaves rounds that pay
  nothing, written as no jobs.
- drift: in each month of 30 rounds (an assumption of the cast's: the
  rulebook leaves a round's length open), the share asked of fee share
  changes hands among the nodes paid in round 1, the round's total held.
  Month m's draws, the first 8 bytes, big-endian, of SHA-256 of
  `<seed>/<node>/<m>/drift`, mod 10^6, plus 1, weigh the nodes; the
  month's shares are the last month's moved toward those weights so that
  half the sum of the moves is the share asked. Rounds 2 to 31 are month
  1, and each of its rounds reaches a thirtieth more of its moves, so
  round 31 holds month 1's shares; month 2 is rounds 32 to 61, and so on.

A ramp is applied to the shares drift leaves, and a shock to the fees both
leave. The same arguments give the same text, byte for byte.
"""
from __future__ import annotations

import dataclasses
import hashlib
from fractions import Fraction

FACE = 10_000  # micro-USDC: one cent, every node's ticket face
MOST_FACES = 100  # a price is at most 100 faces (formats/README.md, Prices)
CAPACITY = 1000
BUDGET = 10**14  # micro-USDC an app holds: no run here spends it
HOLDERS = 3  # holders a node's pooled stake is split among, per entry
STRATEGIES = {"follow_fees": "fee_rounds", "follow_yield": "yield_rounds"}
PLACING = ("largest_gap", "spread")
RULEBOOK_UNBONDING = 21
MONTH = 30  # rounds a month, the cast's own assumption
SHARE_TOLERANCE = Fraction(1, 100)  # of all fees: a share asked is written within it, every round
NEWCOMER = "newcomer"


class Usage(Exception):
    """Arguments the command does not take."""


@dataclasses.dataclass(frozen=True)
class Holders:
    """What a delegator study varies, shared by both casts."""
    active: Fraction = Fraction(0)
    strategy: str = "follow_fees"
    window: int = 7
    unbonding: int = RULEBOOK_UNBONDING
    rounds: int = 20
    seed: int = 1
    look_every_rounds: int | None = None  # the active holders' choices: each written only when given
    least_gain_millionths: int | None = None
    placing: str | None = None
    count: int = HOLDERS  # holders a pooled entry is split among

    def said(self) -> str:
        moves = (f"a share of {decimal(self.active)} of each holding {self.strategy}, {STRATEGIES[self.strategy]}"
                 f" {self.window}, the rest holds" if self.active else "every holder holds")
        chose = "".join(f", {key} {value}" for key, value in self.choices())
        held = f"; {self.count} holders a pooled entry" if self.count != HOLDERS else ""
        return f"{moves}{chose}{held}; unbonding {self.unbonding} rounds; {self.rounds} rounds; seed {self.seed}"

    def staggered(self) -> bool:
        """Whether the rounds between looks, n, are more than a pooled
        entry's holders, so its members look in only some rounds of each n
        and the pooled entries are staggered by an offset (pooled)."""
        return self.look_every_rounds is not None and self.look_every_rounds > self.count

    def choices(self) -> list[tuple[str, int | str]]:
        """The choices given, as an active entry writes them."""
        return [(key, value) for key, value in (("look_every_rounds", self.look_every_rounds),
                                                ("least_gain_millionths", self.least_gain_millionths),
                                                ("placing", self.placing)) if value is not None]


@dataclasses.dataclass(frozen=True)
class Conditions:
    """Conditions on demand, each None when not asked."""
    ramp: tuple[str, Fraction, int, int] | None = None  # node, share reached, over rounds, from round
    shock: tuple[str, Fraction, int] | None = None  # node, share of its fees lost, from round
    drift: Fraction | None = None  # share of fee share that changes hands a month


CONDITION_FLAGS = {"--ramp": "--ramp", "--ramp-share": "--ramp", "--ramp-rounds": "--ramp", "--ramp-from": "--ramp",
                   "--shock": "--shock", "--shock-share": "--shock", "--shock-round": "--shock"}


def decimal(x: Fraction) -> str:
    """A share as typed: 0.3, 1, 0.125."""
    if x.denominator == 1:
        return str(x.numerator)
    for places in range(1, 13):
        if (x * 10**places).denominator == 1:
            whole, part = divmod(int(x * 10**places), 10**places)
            return f"{whole}.{part:0{places}d}"
    return f"{float(x):.6f}"


def share(flag: str, text: str) -> Fraction:
    try:
        x = Fraction(text)
    except (ValueError, ZeroDivisionError):
        raise Usage(f"{flag} takes a share from 0 to 1, such as 0.3") from None
    if not 0 <= x <= 1:
        raise Usage(f"{flag} takes a share from 0 to 1, such as 0.3")
    return x


def whole(flag: str, text: str, least: int = 1) -> int:
    if not text.isdigit() or int(text) < least:
        raise Usage(f"{flag} takes a whole number of at least {least}")
    return int(text)


def arguments(argv: list[str], own: dict[str, object]
              ) -> tuple[Holders, Conditions, str, dict[str, str], list[str]]:
    """The shared flags into Holders and Conditions, --out, the command's own
    flags (own's keys, each taking one value) by name, and the positional
    arguments."""
    h, out, given, rest, asked = {}, None, {}, [], {}
    argv = list(argv)
    while argv:
        flag = argv.pop(0)
        if not flag.startswith("--"):
            rest.append(flag)
            continue
        if not argv:
            raise Usage(f"{flag} takes a value")
        value = argv.pop(0)
        if flag == "--out":
            out = value
        elif flag == "--active":
            h["active"] = share(flag, value)
        elif flag == "--strategy":
            if value not in STRATEGIES:
                raise Usage(f"--strategy is one of {', '.join(STRATEGIES)}")
            h["strategy"] = value
        elif flag in ("--window", "--unbonding", "--rounds"):
            h[flag[2:]] = whole(flag, value)
        elif flag == "--seed":
            h["seed"] = whole(flag, value, 0)
        elif flag == "--look-every-rounds":
            h["look_every_rounds"] = whole(flag, value)
        elif flag == "--least-gain-millionths":
            h["least_gain_millionths"] = whole(flag, value, 0)
        elif flag == "--placing":
            if value not in PLACING:
                raise Usage(f"--placing is one of {', '.join(PLACING)}")
            h["placing"] = value
        elif flag == "--holders":
            h["count"] = whole(flag, value)
        elif flag in CONDITION_FLAGS or flag == "--drift":
            asked[flag] = value
        elif flag in own:
            given[flag] = value
        else:
            raise Usage(f"{flag} is not understood here")
    if out is None:
        raise Usage("--out names the scenario file written")
    if h.get("unbonding", 1) > 840:
        raise Usage("--unbonding takes 1 to 840 rounds (R-25)")
    holders_ = Holders(**h)
    return holders_, conditions(asked, holders_.rounds), out, given, rest


def conditions(asked: dict[str, str], rounds: int) -> Conditions:
    """The conditions on demand from their flags, each condition's flags
    given together."""
    for flag, of in CONDITION_FLAGS.items():
        if flag in asked and of not in asked:
            raise Usage(f"{flag} is given with {of}")
    ramp = shock = drift = None
    if "--ramp" in asked:
        for flag in ("--ramp-share", "--ramp-rounds"):
            if flag not in asked:
                raise Usage(f"--ramp takes {flag}")
        start = whole("--ramp-from", asked.get("--ramp-from", "1"))
        if start >= rounds:
            raise Usage(f"--ramp-from is a round before the last, {rounds}")
        ramp = (asked["--ramp"], share("--ramp-share", asked["--ramp-share"]),
                whole("--ramp-rounds", asked["--ramp-rounds"]), start)
        if not 0 < ramp[1] < 1:
            raise Usage("--ramp-share takes a share above 0 and below 1")
    if "--shock" in asked:
        for flag in ("--shock-share", "--shock-round"):
            if flag not in asked:
                raise Usage(f"--shock takes {flag}")
        shock = (asked["--shock"], share("--shock-share", asked["--shock-share"]),
                 whole("--shock-round", asked["--shock-round"], 2))
        if shock[2] > rounds:
            raise Usage(f"--shock-round is a round of the cast's {rounds}")
        if shock[0] == NEWCOMER:
            raise Usage(f"--shock names a node of the cast, not {NEWCOMER}")
    if "--drift" in asked:
        drift = share("--drift", asked["--drift"])
        if not drift:
            raise Usage("--drift takes a share above 0")
    return Conditions(ramp, shock, drift)


def work(target: int) -> tuple[int, int]:
    """The jobs a round and the price that pay a node about `target`
    micro-USDC a round: of the fewest jobs at 100 faces or less and up to 9
    more, the count whose nearest whole price comes closest to the target
    (of equal, the fewest jobs), at that price, at least one face."""
    least = max(1, -(-target // (FACE * MOST_FACES)))
    best = None
    for jobs in range(least, least + 10):
        faces = max(1, min(MOST_FACES, round(Fraction(target, jobs * FACE))))
        if best is None or abs(jobs * faces * FACE - target) < abs(best[0] * best[1] - target):
            best = (jobs, faces * FACE)
    return best


def head(name: str, said: list[str], h: Holders) -> list[str]:
    out = [f"# {line}" if line else "#" for line in said]
    out += [f'name = "{name}"', f"seed = {h.seed}", f"rounds = {h.rounds}", "",
            "[deployment]", f"unbonding_period_rounds = {h.unbonding}"]
    return out


def capabilities(paid: list[str]) -> list[str]:
    return ["", "[capabilities]", 'idle = { runner = "hello-world" }',
            *(f'{c} = {{ runner = "hello-world" }}' for c in paid)]


def node(name: str, own_lpt: int, capability: str, price: int, enter: int = 1) -> list[str]:
    return ["", "[[orchestrators]]", f'name = "{name}"', f"self_stake_lpt = {own_lpt}",
            f"ticket_face_micro_usdc = {FACE}", 'strategy = "claim_due"',
            *([f"enter_round = {enter}"] if enter > 1 else []),
            f'offers = [ {{ capability = "{capability}", price_micro_usdc = {price}, capacity = {CAPACITY},'
            ' cost_micro_usdc = 0 } ]']


def app(name: str, capability: str, jobs: int, steps: list[tuple[int, int]] = ()) -> list[str]:
    """An app paying one node: its jobs a round, and from each step's
    round on, that step's jobs."""
    out = ["", "[[apps]]", f'name = "{name}"', f"budget_micro_usdc = {BUDGET}", 'route = "lowest_price"',
           f"demand = {{ {capability} = {jobs} }}"]
    if steps:
        out += ["demand_from = [", *(f"  {{ round = {r}, demand = {{ {capability} = {j} }} }}," for r, j in steps), "]"]
    return out


def split(lpt: int, h: Holders, count: int) -> tuple[int, int]:
    """A holding of `lpt` split into an active part and one that holds,
    each as `count` equal holders: each active holder's LPT and each holding
    one's. What `count` equal holders cannot split is not placed."""
    active = lpt * h.active.numerator // h.active.denominator // count
    return active, (lpt - active * count) // count


def holders(name: str, lpt: int, on: str, h: Holders, count: int | None = None, owner: str | None = None,
            offset: int | None = None) -> tuple[list[str], int]:
    """The entries of a holding of `lpt` LPT on node `on`, as `count`
    holders (h.count when not given): <name>-active, which follows the
    strategy with the choices given and the offset, when given, and
    <name>-holding, which holds, each left out when it holds nothing; and
    the LPT placed."""
    count = h.count if count is None else count
    active, holding = split(lpt, h, count)
    out = []
    for part, each, strategy in (("active", active, h.strategy), ("holding", holding, "hold")):
        if each < 1:
            continue
        out += ["", "[[delegators]]", f'name = "{name}-{part}"']
        out += [f"count = {count}"] if count > 1 else []
        out += [f"lpt = {each}", f'strategy = "{strategy}"']
        out += [f"{STRATEGIES[strategy]} = {h.window}"] if strategy in STRATEGIES else []
        if strategy in STRATEGIES:
            for k, v in h.choices():
                out += [f"{k} = {v}" if isinstance(v, int) else f'{k} = "{v}"']
                out += [f"look_offset_rounds = {offset}"] if k == "look_every_rounds" and offset is not None else []
        out += [f'start_on = "{on}"']
        out += [f'owner = "{owner}"'] if owner else []
    return out, (active + holding) * count


def pooled(holdings: list[tuple[str, int, str]], h: Holders) -> tuple[list[str], list[int]]:
    """The pooled entries of each holding (name, LPT, node), in order, as
    holders() writes them, and the LPT each placed. When h.staggered(), the
    k-th of the E holdings with an active entry gives it look_offset_rounds
    floor((k - 1) x n / E), n its look_every_rounds: over n rounds every
    member looks once, and the entries' looks are spread over the n."""
    looking = [name for name, lpt, _ in holdings if split(lpt, h, h.count)[0] >= 1] if h.staggered() else []
    offsets = {name: (k * h.look_every_rounds) // len(looking) for k, name in enumerate(looking)}
    lines, placed = [], []
    for name, lpt, on in holdings:
        entries, each = holders(name, lpt, on, h, offset=offsets.get(name))
        lines += entries
        placed.append(each)
    return lines, placed


def capital_used(fees: list[int], stakes: list[int]) -> Fraction:
    """Sum over nodes of min(fee share, stake share), exactly."""
    f, s = sum(fees), sum(stakes)
    if not f or not s:
        return Fraction(0)
    return sum((min(Fraction(a, f), Fraction(b, s)) for a, b in zip(fees, stakes)), Fraction(0))


@dataclasses.dataclass(frozen=True)
class Plan:
    """What a cast's apps pay, round by round, under its conditions."""
    names: list[str]  # its nodes, the newcomer last when a ramp brings one
    prices: list[int | None]  # each node's price, None for a node paid nothing in any round
    jobs: list[list[int]]  # each node's jobs in each round, 1 on
    enters: int  # the round the newcomer enters, 1 when there is none
    said: list[str]  # what was asked, for the file's comment

    def steps(self, i: int) -> list[tuple[int, int]]:
        """Node i's app's demand steps: each round its jobs change."""
        jobs = self.jobs[i]
        return [(r + 1, jobs[r]) for r in range(1, len(jobs)) if jobs[r] != jobs[r - 1]]


def drawn(seed: int, name: str, month: int) -> int:
    return int.from_bytes(hashlib.sha256(f"{seed}/{name}/{month}/drift".encode()).digest()[:8], "big")


def drifting(names: list[str], start: list[Fraction], moved: Fraction, h: Holders) -> list[list[Fraction]]:
    """Each round's shares under drift: at each month's end, the last
    month's shares moved toward that month's drawn weights so that half
    the sum of the moves is `moved`; each round of the month a thirtieth
    more of the way. Nodes of share 0 at the start take no part."""
    paid = [i for i, s in enumerate(start) if s]
    if len(paid) < 2:
        raise Usage("--drift moves fee share among the nodes paid, and this cast pays fewer than two")
    ends = [start]
    for month in range(1, (h.rounds - 2) // MONTH + 2):
        s = ends[-1]
        weights = {i: drawn(h.seed, names[i], month) % 10**6 + 1 for i in paid}
        total = sum(weights.values())
        w = {i: Fraction(weights[i], total) for i in paid}
        apart = sum((abs(w[i] - s[i]) for i in paid), Fraction(0)) / 2
        room = min((s[i] / (s[i] - w[i]) for i in paid if w[i] < s[i]), default=Fraction(0)) * apart
        if moved > room:
            raise Usage(f"--drift {decimal(moved)} moves more than month {month}'s draws can: at most"
                        f" {float(room):.6f} without a share below 0")
        ends.append([s[i] + (w[i] - s[i]) * moved / apart if i in weights else s[i] for i in range(len(s))])
    path = []
    for r in range(1, h.rounds + 1):
        month = -(-(r - 1) // MONTH)
        part = Fraction(r - 1 - MONTH * (month - 1), MONTH) if month else Fraction(0)
        a, b = ends[max(0, month - 1)], ends[month]
        path.append([x + (y - x) * part for x, y in zip(a, b)])
    return path


def plan(names: list[str], paid: list[tuple[int, int] | None], h: Holders, c: Conditions) -> Plan:
    """Each node's jobs in each round under the conditions asked, from its
    jobs and price in round 1 (`paid`, None for a node paid nothing)."""
    names, prices = list(names), [w[1] if w else None for w in paid]
    base = [w[0] * w[1] if w else 0 for w in paid]
    total = sum(base)
    rounds, said, checked, enters = h.rounds, [], set(), 1
    if total == 0 and (c.ramp or c.shock or c.drift):
        raise Usage("conditions on demand move fees, and this cast pays no node")
    if c.ramp and c.ramp[0] not in names:
        if c.ramp[0] != NEWCOMER:
            raise Usage(f"--ramp names a node of the cast, or {NEWCOMER}: {c.ramp[0]} is neither")
        names.append(NEWCOMER)
        prices.append(None)
        base.append(0)
        enters = c.ramp[3] + 1
    if c.shock and c.shock[0] not in names[:len(paid)]:
        raise Usage(f"--shock names a node of the cast: {c.shock[0]} is not one")
    start = [Fraction(b, total or 1) for b in base]
    shares = [list(start) for _ in range(rounds)]
    if c.drift:
        shares = drifting(names, start, c.drift, h)
        checked |= {i for i, b in enumerate(base) if b}
        said.append(f"Demand drifts: {decimal(c.drift)} of fee share changes hands each month of {MONTH} rounds"
                    f" among the nodes paid in round 1, drawn from the seed, reached evenly round by round;"
                    f" each round's total held.")
    if c.ramp:
        name, reach, over, first = c.ramp
        k = names.index(name)
        if prices[k] is None:
            prices[k] = work(int(reach * total))[1]
        if all(s[k] == 1 for s in shares):
            raise Usage(f"--ramp: {name} is paid all the fees, so no other node can give it any")
        s0 = shares[first - 1][k]
        for r in range(first + 1, rounds + 1):
            s = shares[r - 1]
            now = s0 + (reach - s0) * min(Fraction(1), Fraction(r - first, over))
            rest = 1 - s[k]
            shares[r - 1] = [now if i == k else x * (1 - now) / rest for i, x in enumerate(s)]
        checked.add(k)
        said.append(f"Demand ramps: {name}'s share of all fees moves evenly from its share in round {first} to"
                    f" {decimal(reach)} in round {first + over}, the others' fees in proportion; each round's total held."
                    + (f" {NEWCOMER} enters in round {enters} with its own bond only." if enters > 1 else ""))
    target = [[x * total for x in s] for s in shares]
    if c.shock:
        name, lost, at = c.shock
        k = names.index(name)
        if not base[k]:
            raise Usage(f"--shock: {name} is paid nothing to lose")
        for r in range(at, rounds + 1):
            target[r - 1][k] *= 1 - lost
        checked.add(k)
        said.append(f"Demand falls: {name} loses {decimal(lost)} of its fees from round {at}, the others' unchanged,"
                    f" so each round's total falls with it.")
    jobs = [[0] * len(prices) for _ in range(rounds)]
    worst = Fraction(0)
    for r in range(rounds):  # a round whose fees all go is written with no jobs
        jobs[r], miss = whole_jobs(target[r], prices, checked)
        if miss > SHARE_TOLERANCE:
            i = max(checked, key=lambda i: (share_miss(jobs[r], prices, target[r], i), -i))
            raise Usage(f"{names[i]}'s share asked in round {r + 1}, {float(target[r][i] / sum(target[r])):.6f},"
                        f" cannot be written in whole jobs at the prices within {decimal(SHARE_TOLERANCE)}:"
                        f" {float(miss):.6f} off at best")
        worst = max(worst, miss)
        busy = [i for i, j in enumerate(jobs[r]) if j > CAPACITY]
        if said and busy:
            i = busy[0]
            raise Usage(f"{names[i]} would be sent {jobs[r][i]} jobs in round {r + 1}, above its capacity of"
                        f" {CAPACITY}: its price, {prices[i]} micro-USDC, is too low for the share asked")
    jobs = [[jobs[r][i] for r in range(rounds)] for i in range(len(prices))]
    if said:
        said.append(f"Each node's fees are whole jobs at its price: each share asked is written within"
                    f" {decimal(SHARE_TOLERANCE)} of all fees in every round, {float(worst):.6f} at most here.")
    return Plan(names, prices, jobs, enters, said)


def share_miss(jobs: list[int], prices: list[int | None], target: list[Fraction], i: int) -> Fraction:
    """How far node i's share of the fees `jobs` pay is from its share of `target`."""
    fees = [j * (p or 0) for j, p in zip(jobs, prices)]
    return abs(Fraction(fees[i], sum(fees) or 1) - target[i] / sum(target))


def whole_jobs(target: list[Fraction], prices: list[int | None], checked: set[int]) -> tuple[list[int], Fraction]:
    """A round's jobs for each node's target fees, and the largest miss of
    a checked node's share: each the whole number nearest its target (of
    two as near, the larger), or, while a share asked misses by more than
    half a job of the dearest checked node over the round's target total,
    the other whole number next to its target where that lowers the
    largest miss, one node at a time, the node first in the cast's order
    of those that lower it most."""
    jobs = [int(t / p + Fraction(1, 2)) if p else 0 for t, p in zip(target, prices)]
    total = sum(target)
    if not total:  # a round no node is paid in: no share is asked
        return jobs, Fraction(0)

    def worst(j: list[int]) -> Fraction:
        paid = sum(n * (p or 0) for n, p in zip(j, prices)) or 1
        return max((abs(Fraction(j[i] * prices[i], paid) - target[i] / total) for i in checked), default=Fraction(0))

    aim = max((Fraction(prices[i], 2) for i in checked), default=Fraction(0)) / total
    miss = worst(jobs)
    while miss > aim:
        best = None
        for i, p in enumerate(prices):
            if not p or target[i] / p == int(target[i] / p):
                continue
            other = list(jobs)
            low = int(target[i] / p)
            other[i] = low + 1 if jobs[i] == low else low
            trial = worst(other)
            if best is None or trial < best[0]:
                best = (trial, other)
        if best is None or best[0] >= miss:
            break
        miss, jobs = best
    return jobs, miss


def market(p: Plan, own: list[int]) -> list[str]:
    """The capabilities, nodes and apps of a plan, each node with its own
    bond (own, the newcomer's included)."""
    work_ = [f"work-{name}" if price else "idle" for name, price in zip(p.names, p.prices)]
    lines = capabilities([w for w in work_ if w != "idle"])
    for i, (name, o, price) in enumerate(zip(p.names, own, p.prices)):
        lines += node(name, o, work_[i], price or FACE, p.enters if name == NEWCOMER else 1)
    for i, (name, price) in enumerate(zip(p.names, p.prices)):
        if price:
            lines += app(f"app-{name}", work_[i], p.jobs[i][0], p.steps(i))
    return lines
