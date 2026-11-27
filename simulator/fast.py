"""The fast world: a scenario with no chain, as a loop over the calculator.

It computes no rule. Each act becomes the calculator's ledger steps (a job
is k `redeem` steps of its node's face, created and redeemed in the round it
was sent), and every figure is read from what the calculator returns: a
job's outcome and what it settled from a ledger call of that job alone, a
round's fees by node and each node's stake from a ledger call of the whole
round. The calculator replays a ledger from fresh state on every call, so
each call starts from the state the calculator gave at the end of the
round before (each app's deposit and earmarks, as its own figures), not
from the run's first acts. The calculator still walks its rounds from 0 on
each call, so a call costs more as the chain round grows.

What it assumes, against a run on a chain: a job settles in the round it
was sent; no jobs run at once, so capacity never binds; no latency, no
gas. A delegator act is refused: the starting bonds are the only stake.
A file whose [deployment] changes a value, that has [buyback], whose node claims, or whose
delegator has a strategy that acts is refused UNKNOWN_NAME before anything
starts: the fast world has no ledger steps for them yet.
A job its app's funds pay only in part books its whole price and keeps
what the calculator paid of it; the rest stays carried. A live signer
refuses such a job instead.
"""
from __future__ import annotations

import os

import figures
import scenario
from world import Job, NodeView, OfferView, RoundRead, View

FIRST_CHAIN_ROUND = 2  # bonds made in chain round 1 count from round 2: the file's round 1
STAND_INS = ("Every ticket wins",
             "A job settles in the round it was sent",
             "No jobs at once: capacity never binds",
             "No latency and no gas",
             "An earmark of one ticket face for each node, beside the budget",
             "cost_micro_usdc, the file's assumed cost of a job",
             "A job its app's funds pay only in part books its whole price")
TEST_FAULT = "LP2_SIMULATOR_TEST_FAULT"


class FastWorldError(Exception):
    """An act the fast world has no ledger step for, or a calculator call it cannot use."""


def unsupported(s: scenario.Scenario) -> None:
    """Refuse, before anything starts, a setting the fast world would
    otherwise ignore: a changed deployment value, a strategy that acts."""
    if s.deployment:
        raise scenario.ScenarioError(scenario.UNKNOWN_NAME, "[deployment]", "the fast world does not change "
                                     + ", ".join(s.deployment) + ": run it live")
    if s.buyback:
        raise scenario.ScenarioError(scenario.UNKNOWN_NAME, "[buyback]", "the fast world has no pool or Buyback:"
                                     " run it live")
    for p in (*s.orchestrators, *s.delegators):
        if p.strategy != "hold":
            raise scenario.ScenarioError(scenario.UNKNOWN_NAME, p.name, f"the fast world has no strategy {p.strategy}:"
                                         " run it live")


class FastWorld:
    def __init__(self, s: scenario.Scenario):
        if os.environ.get(TEST_FAULT):
            raise FastWorldError(f"{TEST_FAULT} is a fault of a live node's advertised price; the fast world has none")
        unsupported(s)
        if s.apps and not s.orchestrators:
            raise FastWorldError("the file has apps and no orchestrator: the calculator funds a payer only toward a node")
        self.s = s
        self.nodes = {o.name: o for o in s.orchestrators}
        self.apps = {a.name: a for a in s.apps}
        self.chain_round = FIRST_CHAIN_ROUND
        self.jobs: list[dict] = []  # the round's redeem steps, in the order its jobs were sent
        self.settled: dict[str, dict[str, int]] = {}
        self.tickets: dict[str, dict[int, int]] = {}  # the round's tickets by node, {gross: count}
        file = {a.name: (a.budget_micro_usdc, {o.name: o.face_micro_usdc for o in s.orchestrators}) for a in s.apps}
        steps = self.state(s.apps, file, FIRST_CHAIN_ROUND - 1) + self.observe(FIRST_CHAIN_ROUND)
        out = self.ledger(steps)
        self.funds = self.start = self.carried(out)  # each app's (deposit, earmarks by node): now, and at the round's start
        self.stake = self.observed(steps, out, FIRST_CHAIN_ROUND)
        self.fees_last: dict[str, int] = {}

    # --- the calculator -------------------------------------------------------

    def ledger(self, steps: list[dict]) -> dict:
        calculate, parameters, _ = figures.calculator()
        for i, step in enumerate(steps, 1):
            step["step"] = str(i)
        try:
            return calculate("ledger", {"steps": steps}, parameters, {})
        except ValueError as error:
            raise FastWorldError(f"the calculator refused the ledger: {error}") from None

    def state(self, apps, funds: dict, at: int) -> list[dict]:
        """The ledger as it stands at chain round `at`: every node registered,
        the starting bonds, and each app's deposit and earmarks as `funds`
        gives them (the file's at the start, the calculator's after)."""
        steps = [{"round": str(at), "action": "register", "node": o.name} for o in self.s.orchestrators]
        bonds = [(o.name, o.name, o.self_stake_lpt) for o in self.s.orchestrators]
        bonds += [(d.name, d.start_on, d.lpt) for d in self.s.delegators]
        for holder, node, lpt in bonds:
            if lpt:
                wei = str(lpt * scenario.LPT_WEI)
                steps.append({"round": str(at), "action": "grant_lpt", "to": holder, "amount_wei": wei})
                steps.append({"round": str(at), "action": "bond", "holder": holder, "node": node, "amount_wei": wei})
        for a in apps:
            deposit, earmarks = funds[a.name]
            for i, o in enumerate(self.s.orchestrators):
                steps.append({"round": str(at), "action": "fund", "payer": a.name,
                              "deposit_micro_usdc": str(deposit if i == 0 else 0), "node": o.name,
                              "earmark_micro_usdc": str(earmarks.get(o.name, 0))})
        return steps

    def observe(self, at: int) -> list[dict]:
        return [{"round": str(at), "action": "observe_stake", "node": o.name} for o in self.s.orchestrators]

    @staticmethod
    def observed(steps: list[dict], out: dict, at: int) -> dict[str, int]:
        """Each node's stake at round `at`, as the calculator observed it."""
        stake = {o["step"]: int(o["stake_wei"]) for o in out["observed"]}
        return {x["node"]: stake[x["step"]] for x in steps
                if x["action"] == "observe_stake" and x["round"] == str(at)}

    def carried(self, out: dict) -> dict[str, tuple[int, dict[str, int]]]:
        return {a: (int(out["deposits_micro_usdc"][a]), {n: int(v) for n, v in out["earmarks_micro_usdc"][a].items()})
                for a in out["deposits_micro_usdc"]}

    # --- the world --------------------------------------------------------------

    def view(self, name: str) -> View:
        nodes = {o.name: NodeView({x.capability: OfferView(x.price_micro_usdc, x.capacity) for x in o.offers},
                                  self.fees_last.get(o.name, 0), self.stake[o.name])
                 for o in self.s.orchestrators}
        deposit = self.funds[name][0] if name in self.funds else 0
        return View(self.chain_round - FIRST_CHAIN_ROUND + 1, nodes, {"deposit_micro_usdc": deposit})

    def apply(self, act: Job) -> dict:
        """A job as k redeem steps of its node's face, in a ledger of this
        app's funds alone: its outcome, the calculator's first refusal code,
        and what it booked (its price, when anything of it was paid)."""
        if not isinstance(act, Job):
            raise FastWorldError(f"{act!r}: the fast world has no ledger step for this act")
        if act.to is None:
            return {"outcome": "refused", "code": "no_offering", "booked_micro_usdc": 0}
        face = self.nodes[act.to].face_micro_usdc
        faces, rest = divmod(act.price_micro_usdc, face)
        if rest or not faces:
            raise FastWorldError(f"{act.who}'s job to {act.to} at {act.price_micro_usdc} is not whole faces of {face}")
        r = self.chain_round
        redeems = [{"round": str(r), "action": "redeem", "ticket": f"{act.who}/{len(self.jobs)}", "payer": act.who,
                    "node": act.to, "created_round": str(r), "face_micro_usdc": str(face)} for _ in range(faces)]
        for i, x in enumerate(redeems):
            x["ticket"] += f"/{i}"
        self.funds_before = self.funds
        out = self.ledger(self.state([self.apps[act.who]], self.funds, r - 1) + [dict(x) for x in redeems])
        paid = int(out["fees_micro_usdc"].get(str(r), {}).get(act.to, 0))
        self.funds = {**self.funds, act.who: self.carried(out)[act.who]}
        self.jobs += redeems
        mine = self.settled.setdefault(act.who, {})
        mine[act.to] = mine.get(act.to, 0) + paid
        # Each ticket's gross, which R-03 splits on its own: the face, unless the
        # app's funds paid the job in part, when each prefix of its tickets is asked.
        grosses = [face] * faces if paid == faces * face else self.ticket_grosses(act, redeems, r)
        counts = self.tickets.setdefault(act.to, {})
        for gross in grosses:
            if gross:
                counts[gross] = counts.get(gross, 0) + 1
        code = out["refused"][0]["code"] if out["refused"] else None
        return {"outcome": "refused" if code else "succeeded", "code": code,
                "booked_micro_usdc": act.price_micro_usdc if paid else 0}

    def ticket_grosses(self, act: Job, redeems: list[dict], r: int) -> list[int]:
        """What each of a job's tickets paid, from a ledger of each prefix of them."""
        paid, out = 0, []
        for i in range(1, len(redeems) + 1):
            got = self.ledger(self.state([self.apps[act.who]], self.funds_before, r - 1) + [dict(x) for x in redeems[:i]])
            now = int(got["fees_micro_usdc"].get(str(r), {}).get(act.to, 0))
            out.append(now - paid)
            paid = now
        return out

    def end_round(self) -> RoundRead:
        """The round as one ledger from its start: its fees by node and each
        node's stake, the calculator's. Its jobs' own ledgers must agree."""
        r = self.chain_round
        steps = self.state(self.s.apps, self.start, r - 1) + [dict(x) for x in self.jobs]
        steps += self.observe(r) + self.observe(r + 1)
        out = self.ledger(steps)
        fees = {n: int(v) for n, v in out["fees_micro_usdc"].get(str(r), {}).items() if int(v)}
        by_node: dict[str, int] = {}
        for payer in self.settled.values():
            for n, v in payer.items():
                by_node[n] = by_node.get(n, 0) + v
        if {n: v for n, v in by_node.items() if v} != fees or self.carried(out) != self.funds:
            raise FastWorldError(f"chain round {r}: the round's ledger and its jobs' ledgers differ")
        if {n: sum(g * c for g, c in t.items()) for n, t in self.tickets.items() if t} != fees:
            raise FastWorldError(f"chain round {r}: the jobs' tickets do not add up to the round's fees")
        read = RoundRead(r, fees, self.observed(steps, out, r), self.settled, tickets_micro_usdc=self.tickets)
        self.stake = self.observed(steps, out, r + 1)
        self.fees_last, self.settled, self.jobs, self.start, self.tickets = fees, {}, [], self.funds, {}
        self.chain_round = r + 1
        return read
