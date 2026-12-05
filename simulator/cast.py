"""Scenario text for a cast written from a few numbers, shared by
simulator/cast-network and simulator/cast-capital-used.

Each cast is nodes that each serve one capability of their own, paid by one
app of their own a fixed number of jobs a round, so a node's fees are
exactly its share of the round's fees, every round. A node earning nothing
offers `idle`, which no app asks for. Prices are whole faces of 10,000
micro-USDC (a cent), 1 to 100 faces a job. Each node's stake is its own
bond plus the stake of its holders: three holders a node, one entry that
moves and one that holds, and for the network cast the largest wallets,
each an actor of its own (`owner`).

What a delegator study varies are the arguments the two commands share
(Holders): the share of each holding that is active, the active holders'
strategy and the rounds it reads, the unbonding wait, rounds and seed.
Inactive stake holds. Every value is whole: a holding's active part is
floor(holding x share), and what three equal holders cannot split goes to
the node's own bond. The same arguments give the same text, byte for byte.
"""
from __future__ import annotations

import dataclasses
from fractions import Fraction

FACE = 10_000  # micro-USDC: one cent, every node's ticket face
MOST_FACES = 100  # a price is at most 100 faces (formats/README.md, Prices)
CAPACITY = 1000
BUDGET = 10**14  # micro-USDC an app holds: no run here spends it
HOLDERS = 3  # holders a node's pooled stake is split among, per entry
STRATEGIES = {"follow_fees": "fee_rounds", "follow_yield": "yield_rounds"}
RULEBOOK_UNBONDING = 21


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

    def said(self) -> str:
        moves = (f"a share of {decimal(self.active)} of each holding {self.strategy}, {STRATEGIES[self.strategy]}"
                 f" {self.window}, the rest holds" if self.active else "every holder holds")
        return f"{moves}; unbonding {self.unbonding} rounds; {self.rounds} rounds; seed {self.seed}"


SHARED_USAGE = ("[--active <share>] [--strategy follow_fees|follow_yield] [--window <rounds>]\n"
                "        [--unbonding <rounds>] [--rounds <n>] [--seed <n>] --out <file>")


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


def arguments(argv: list[str], own: dict[str, object]) -> tuple[Holders, str, dict[str, str], list[str]]:
    """The shared flags into Holders, --out, the command's own flags (own's
    keys, each taking one value) by name, and the positional arguments."""
    h, out, given, rest = {}, None, {}, []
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
        elif flag in own:
            given[flag] = value
        else:
            raise Usage(f"{flag} is not understood here")
    if out is None:
        raise Usage("--out names the scenario file written")
    if h.get("unbonding", 1) > 840:
        raise Usage("--unbonding takes 1 to 840 rounds (R-25)")
    return Holders(**h), out, given, rest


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


def node(name: str, own_lpt: int, capability: str, price: int) -> list[str]:
    return ["", "[[orchestrators]]", f'name = "{name}"', f"self_stake_lpt = {own_lpt}",
            f"ticket_face_micro_usdc = {FACE}", 'strategy = "claim_due"',
            f'offers = [ {{ capability = "{capability}", price_micro_usdc = {price}, capacity = {CAPACITY},'
            ' cost_micro_usdc = 0 } ]']


def app(name: str, capability: str, jobs: int) -> list[str]:
    return ["", "[[apps]]", f'name = "{name}"', f"budget_micro_usdc = {BUDGET}", 'route = "lowest_price"',
            f"demand = {{ {capability} = {jobs} }}"]


def split(lpt: int, h: Holders, count: int) -> tuple[int, int]:
    """A holding of `lpt` split into an active part and one that holds,
    each as `count` equal holders: each active holder's LPT and each holding
    one's. What `count` equal holders cannot split is not placed."""
    active = lpt * h.active.numerator // h.active.denominator // count
    return active, (lpt - active * count) // count


def holders(name: str, lpt: int, on: str, h: Holders, count: int = HOLDERS, owner: str | None = None
            ) -> tuple[list[str], int]:
    """The entries of a holding of `lpt` LPT on node `on`: <name>-active,
    which follows the strategy, and <name>-holding, which holds, each
    left out when it holds nothing; and the LPT placed."""
    active, holding = split(lpt, h, count)
    out = []
    for part, each, strategy in (("active", active, h.strategy), ("holding", holding, "hold")):
        if each < 1:
            continue
        out += ["", "[[delegators]]", f'name = "{name}-{part}"']
        out += [f"count = {count}"] if count > 1 else []
        out += [f"lpt = {each}", f'strategy = "{strategy}"']
        out += [f"{STRATEGIES[strategy]} = {h.window}"] if strategy in STRATEGIES else []
        out += [f'start_on = "{on}"']
        out += [f'owner = "{owner}"'] if owner else []
    return out, (active + holding) * count


def capital_used(fees: list[int], stakes: list[int]) -> Fraction:
    """Sum over nodes of min(fee share, stake share), exactly."""
    f, s = sum(fees), sum(stakes)
    return sum((min(Fraction(a, f), Fraction(b, s)) for a, b in zip(fees, stakes)), Fraction(0))
