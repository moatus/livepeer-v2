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
  From the last month's end s, month m draws a direction: each node's
  share times exp(sigma z), z the standard normal of SHA-256 of
  `<seed>/<node>/<m>/drift` (normal), renormalized; sigma is solved once,
  so that the share changing hands from the start shares to such a
  direction is the share asked on average over SAMPLES draws. The month's
  end is s moved toward the direction by exactly the share asked,
  rounded to millionths that sum to 1. A direction nearer s than the
  share asked, or an end that would leave a paid node at 0, is drawn
  again (`/retry/<j>`), at most MOST_REDRAWS times, then refused (64);
  the redraws are counted in the file's comment. Rounds 2 to 31 are
  month 1, each a thirtieth more of the way, so round 31 holds month 1's
  end; month 2 is rounds 32 to 61, and so on. A drift cast prices each
  paid node anew (drift_prices) so whole jobs follow the shares closely:
  the share that changed hands in each full month, between the whole-job
  fees of rounds 1 and 31, 31 and 61 and so on, is printed and written in
  the comment, and must be within TURNOVER_TOLERANCE of the share asked,
  or the cast is refused (64). With a ramp or a shock as well, that holds
  for each full month that ends before the round the other condition
  first moves fees in (the ramp's first round, the shock's round); the
  months after are printed as written, since the other condition moves
  fees too. The SHOWN_MISSES nodes whose share misses most in some round
  are printed with that miss. Shares
  drift from where fees are, independent of stake, so a path may heal or
  worsen capital used: each command prints capital used round by round
  were no holder to move.

A ramp is applied to the shares drift leaves, and a shock to the fees both
leave. The same arguments give the same text, byte for byte.
"""
from __future__ import annotations

import dataclasses
import hashlib
import math
import statistics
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
MILLION = 10**6
MOST_REDRAWS = 20  # seeded redraws of a month's drift direction before the cast is refused
SAMPLES = 200  # drawn directions sigma is solved over
DRIFT_FACES = 10  # the most faces a drift cast prices a job at, where its round-1 fees allow
SHOWN_MISSES = 3  # the nodes whose largest miss of their share a drift cast prints, largest first
TURNOVER_TOLERANCE = Fraction(5, 1000)  # of all fees: each full month's realized turnover within it of the asked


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
    printed: list[str] = dataclasses.field(default_factory=list)  # what the command prints of it

    def steps(self, i: int) -> list[tuple[int, int]]:
        """Node i's app's demand steps: each round its jobs change."""
        jobs = self.jobs[i]
        return [(r + 1, jobs[r]) for r in range(1, len(jobs)) if jobs[r] != jobs[r - 1]]


def normal(seed: int, name: str, month: int | str, redraw: int = 0) -> float:
    """A standard normal draw: the inverse normal of the uniform the first 8
    bytes, big-endian, of SHA-256 of `<seed>/<name>/<month>/drift` give
    ((x + 1/2) / 2^64), `/retry/<j>` appended for the j-th redraw. A
    uniform that rounds to 1.0 as a float (the top 1,024 values of x) has
    no inverse: `/again` is appended and the hash taken again."""
    key = f"{seed}/{name}/{month}/drift" + (f"/retry/{redraw}" if redraw else "")
    while True:
        u = (int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big") + 0.5) / 2**64
        if u < 1.0:
            return statistics.NormalDist().inv_cdf(u)
        key += "/again"


def direction(s: dict[int, Fraction], z: dict[int, float], sigma: float) -> dict[int, Fraction]:
    """Shares s each times exp(sigma z), renormalized, exactly from their
    floats taken to 10^-15."""
    raw = {i: float(s[i]) * math.exp(sigma * z[i]) for i in s}
    total = sum(raw.values())
    whole = {i: round(x / total * 10**15) for i, x in raw.items()}
    return {i: Fraction(x, sum(whole.values())) for i, x in whole.items()}


def apart(s: dict[int, Fraction], w: dict[int, Fraction]) -> Fraction:
    """Half the sum of the moves from s to w: the share that changes hands."""
    return sum((abs(w[i] - s[i]) for i in s), Fraction(0)) / 2


def spread_of(start: dict[int, Fraction], moved: Fraction, names: list[str], seed: int) -> float:
    """sigma for which the expected share changing hands from the start
    shares to their drawn direction is `moved`: the mean over SAMPLES drawn
    directions (`<seed>/<node>/sigma-<k>/drift`), solved by halving."""
    z = [{i: normal(seed, names[i], f"sigma-{k}") for i in start} for k in range(SAMPLES)]
    s = {i: float(x) for i, x in start.items()}

    def mean(sigma: float) -> float:
        out = 0.0
        for zk in z:
            raw = {i: s[i] * math.exp(sigma * zk[i]) for i in s}
            total = sum(raw.values())
            out += sum(abs(raw[i] / total - s[i]) for i in s) / 2
        return out / len(z)
    low, high = 0.0, 16.0
    if mean(high) < moved:
        raise Usage(f"--drift {decimal(moved)} is more than these shares can change hands in a month: at most about"
                    f" {mean(high):.4f}")
    for _ in range(40):
        mid = (low + high) / 2
        low, high = (mid, high) if mean(mid) < moved else (low, mid)
    return high


def millionths(x: dict[int, Fraction]) -> dict[int, Fraction]:
    """Shares summing to 1 rounded to millionths summing to exactly 10^6:
    each floored, and the millionths left over one each to the largest
    remainders (of equal, the first)."""
    units = {i: int(v * MILLION) for i, v in x.items()}
    left = MILLION - sum(units.values())
    for i in sorted(x, key=lambda i: (-(x[i] * MILLION - units[i]), i))[:left]:
        units[i] += 1
    return {i: Fraction(u, MILLION) for i, u in units.items()}


@dataclasses.dataclass(frozen=True)
class Drift:
    """Month ends of a drift and how they were reached."""
    ends: list[list[Fraction]]  # the shares at the end of month 0 (the start), 1, 2, ...
    sigma: float
    redraws: int  # seeded redraws taken, over all months


def drifting(names: list[str], start: list[Fraction], moved: Fraction, h: Holders) -> Drift:
    """Each month's end under drift: from the last month's end s, the
    drawn direction w (s times exp(sigma z), renormalized), and s moved
    toward it so that exactly `moved` changes hands, s + (w - s) x moved /
    apart(s, w), rounded to millionths summing to 1. Where w is less than
    `moved` from s, or a node paid at the start would round to 0, the
    direction is drawn again (`/retry/<j>`), at most MOST_REDRAWS times,
    then the cast is refused. Nodes of share 0 at the start take no part."""
    paid = [i for i, x in enumerate(start) if x]
    if len(paid) < 2:
        raise Usage("--drift moves fee share among the nodes paid, and this cast pays fewer than two")
    sigma = spread_of({i: start[i] for i in paid}, moved, names, h.seed)
    ends, redraws = [list(start)], 0
    for month in range(1, (h.rounds - 2) // MONTH + 2):
        s = {i: ends[-1][i] for i in paid}
        for j in range(MOST_REDRAWS + 1):
            w = direction(s, {i: normal(h.seed, names[i], month, j) for i in paid}, sigma)
            far = apart(s, w)
            if far >= moved:
                end = millionths({i: s[i] + (w[i] - s[i]) * moved / far for i in paid})
                if all(end.values()):
                    break
            redraws += 1 if j < MOST_REDRAWS else 0
        else:
            raise Usage(f"--drift {decimal(moved)}: month {month}'s direction, drawn {MOST_REDRAWS + 1} times, never"
                        f" moved that much with every paid node above 0")
        ends.append([end.get(i, x) for i, x in enumerate(ends[-1])])
    return Drift(ends, sigma, redraws)


def path_of(ends: list[list[Fraction]], rounds: int) -> list[list[Fraction]]:
    """Each round's shares between month ends: rounds 2 to 31 are month 1,
    each a thirtieth more of the way, round 31 at month 1's end, and so on."""
    out = []
    for r in range(1, rounds + 1):
        month = -(-(r - 1) // MONTH)
        part = Fraction(r - 1 - MONTH * (month - 1), MONTH) if month else Fraction(0)
        a, b = ends[max(0, month - 1)], ends[month]
        out.append([x + (y - x) * part for x, y in zip(a, b)])
    return out


def drift_prices(prices: list[int | None], base: list[int], target: list[list[Fraction]]) -> list[int | None]:
    """Each priced node's price under drift, in whole faces: of those at
    which its round-1 fees are whole jobs (so round 1 is as before) and
    its most fees of any round fit its capacity, the largest up to
    DRIFT_FACES; else the least such above it, up to MOST_FACES; else the
    least that fits its capacity. A price of DRIFT_FACES is one job in
    DRIFT_FACES x FACE / the round's fees of the fees moving."""
    out = []
    for i, p in enumerate(prices):
        if p is None:
            out.append(None)
            continue
        need = max(1, math.ceil(max(t[i] for t in target) / (CAPACITY * FACE)))
        whole = [f for f in range(need, MOST_FACES + 1) if base[i] % (f * FACE) == 0] if base[i] else []
        below = [f for f in whole if f <= DRIFT_FACES]
        out.append((below[-1] if below else whole[0] if whole else max(need, DRIFT_FACES if not base[i] else need))
                   * FACE)
    return out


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
    drift = None
    if c.drift:
        drift = drifting(names, start, c.drift, h)
        shares = path_of(drift.ends, rounds)
        checked |= {i for i, b in enumerate(base) if b}
        said.append(f"Demand drifts: {decimal(c.drift)} of fee share changes hands each month of {MONTH} rounds"
                    f" among the nodes paid in round 1, toward shares drawn from the seed as each node's share times"
                    f" a log-normal factor (sigma {drift.sigma:.4f}), reached evenly round by round; each round's"
                    f" total held.")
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
    if drift:
        prices = drift_prices(prices, base, target)
    jobs = [[0] * len(prices) for _ in range(rounds)]
    worst = Fraction(0)
    # Drift alone up to the round a ramp or a shock first moves fees (the ramp's first round, the shock's round):
    # its rounds are fitted, and its full months held to the share asked; the months after are as written.
    until = min(([c.ramp[3]] if c.ramp else []) + ([c.shock[2]] if c.shock else []), default=rounds + 1)
    fitted = drift_jobs(target[:until - 1], prices, c.drift) if drift else []
    per_node: dict[int, tuple[Fraction, int]] = {}  # each checked node's largest miss of its share, and its round
    for r in range(rounds):  # a round whose fees all go is written with no jobs
        if r < len(fitted):
            jobs[r] = fitted[r]
            miss = max(share_miss(jobs[r], prices, target[r], i) for i in checked)
        else:
            jobs[r], miss = whole_jobs(target[r], prices, checked)
        if miss > SHARE_TOLERANCE:
            i = max(checked, key=lambda i: (share_miss(jobs[r], prices, target[r], i), -i))
            raise Usage(f"{names[i]}'s share asked in round {r + 1}, {float(target[r][i] / sum(target[r])):.6f},"
                        f" cannot be written in whole jobs at the prices within {decimal(SHARE_TOLERANCE)}:"
                        f" {float(miss):.6f} off at best")
        worst = max(worst, miss)
        if drift:
            fees, aim = [j * (p or 0) for j, p in zip(jobs[r], prices)], sum(target[r])
            for i in checked:
                x = abs(Fraction(fees[i], sum(fees) or 1) - target[r][i] / aim) if aim else Fraction(0)
                if x > per_node.get(i, (-1, 0))[0]:
                    per_node[i] = (x, r + 1)
        busy = [i for i, j in enumerate(jobs[r]) if j > CAPACITY]
        if said and busy:
            i = busy[0]
            raise Usage(f"{names[i]} would be sent {jobs[r][i]} jobs in round {r + 1}, above its capacity of"
                        f" {CAPACITY}: its price, {prices[i]} micro-USDC, is too low for the share asked")
    jobs = [[jobs[r][i] for r in range(rounds)] for i in range(len(prices))]
    if said:
        said.append(f"Each node's fees are whole jobs at its price: each share asked is written within"
                    f" {decimal(SHARE_TOLERANCE)} of all fees in every round, {float(worst):.6f} at most here.")
    printed = []
    if drift:
        months = [changed_hands([js[r - MONTH] * (p or 0) for js, p in zip(jobs, prices)],
                                [js[r] * (p or 0) for js, p in zip(jobs, prices)]) for r in range(MONTH, rounds, MONTH)]
        held = [i for i in range(len(months)) if MONTH * (i + 1) + 1 < until]  # month i + 1 ends in that round
        far = [i for i in held if abs(months[i] - c.drift) > TURNOVER_TOLERANCE]
        if far:
            raise Usage(f"--drift {decimal(c.drift)}: month {far[0] + 1}'s fee share changing hands in whole jobs,"
                        f" {float(months[far[0]]):.6f}, is not within {decimal(TURNOVER_TOLERANCE)} of it")
        each = " ".join(f"{float(x):.4f}" for x in months)
        line = (f"Drift as written, in whole jobs: fee share changing hands in each of the {len(months)} full months"
                f" {each}" + (f" (min {float(min(months)):.4f}, mean {float(sum(months) / len(months)):.4f},"
                              f" max {float(max(months)):.4f})" if months else "")
                + (f", each within {decimal(TURNOVER_TOLERANCE)} of {decimal(c.drift)}" if len(held) == len(months) else
                   f", {'none' if not held else f'months 1 to {len(held)}'} held within {decimal(TURNOVER_TOLERANCE)} of"
                   f" {decimal(c.drift)}, those after as written, with the {'ramp' if c.ramp and until == c.ramp[3] else 'shock'}"
                   f"'s moves from round {until}") + "; the largest misses of a node's share "
                + ", ".join(f"{names[i]} {float(x):.6f} (round {r})" for i, (x, r) in
                            sorted(per_node.items(), key=lambda kv: (-kv[1][0], kv[0]))[:SHOWN_MISSES])
                + f"; {drift.redraws} redraw(s).")
        said.append(line)
        printed.append(line)
    return Plan(names, prices, jobs, enters, said, printed)


def changed_hands(a: list[int], b: list[int]) -> Fraction:
    """Half the sum of the moves between two fee vectors, each normalized."""
    sa, sb = sum(a), sum(b)
    return Fraction(sum(abs(x * sb - y * sa) for x, y in zip(a, b)), 2 * sa * sb)


def drift_jobs(target: list[list[Fraction]], prices: list[int | None], moved: Fraction) -> list[list[int]]:
    """Each round's jobs under drift alone: each node's whole number of
    jobs nearest its target (of two as near, the larger). At each full
    month's end (rounds 31, 61, ...) each node may take the other whole
    number next to its target instead, one node at a time, the node first
    in the cast's order of those that bring the fee share changing hands
    since the last month's end (changed_hands) nearest `moved`, while one
    does: a choice of rounding, each node within a job of its target."""
    def fees(js: list[int]) -> list[int]:
        return [j * (p or 0) for j, p in zip(js, prices)]
    jobs = [[int(t / p + Fraction(1, 2)) if p else 0 for t, p in zip(row, prices)] for row in target]
    for end in range(MONTH, len(target), MONTH):
        before, js = fees(jobs[end - MONTH]), jobs[end]
        miss = abs(changed_hands(before, fees(js)) - moved)
        while miss:
            best = None
            for i, p in enumerate(prices):
                if not p or target[end][i] / p == int(target[end][i] / p):
                    continue
                low = int(target[end][i] / p)
                other = list(js)
                other[i] = low + 1 if js[i] == low else low
                trial = abs(changed_hands(before, fees(other)) - moved)
                if best is None or trial < best[0]:
                    best = (trial, other)
            if best is None or best[0] >= miss:
                break
            miss, js = best
        jobs[end] = js
    return jobs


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


def passive(p: Plan, stakes: list[int]) -> str:
    """Capital used each round were no holder to move: the stakes as
    written (the newcomer's from the round it enters) against the fees as
    written, its start, mean, least and end, as the command prints it."""
    by_round = []
    for r in range(len(p.jobs[0])):
        fees = [js[r] * (price or 0) for js, price in zip(p.jobs, p.prices)]
        held = [0 if name == NEWCOMER and r + 1 < p.enters else s for name, s in zip(p.names, stakes)]
        by_round.append(capital_used(fees, held))
    least = min(range(len(by_round)), key=lambda r: (by_round[r], r))
    return (f"  were no holder to move, capital used would start at {float(by_round[0]):.4f}, average"
            f" {float(sum(by_round) / len(by_round)):.4f}, be least in round {least + 1} at {float(by_round[least]):.4f}"
            f" and end at {float(by_round[-1]):.4f}")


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
