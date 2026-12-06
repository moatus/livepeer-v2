"""The fast world: a scenario with no chain, as a loop over the calculator.

It computes no rule. The run is one calculator ledger (figures.ledger),
stepped as the run goes, and every act becomes its steps: a job is k
`redeem` steps of its node's face, created and redeemed in the round it was
sent; a transfer, a claim, a withdrawal of parts, an unbond and a
withdrawal of unbonded LPT are the steps of the same names; a [deployment] value is the authority's `announce` at setup,
and the file's round 1 is the round after the one the calculator says it
counts from. Every figure is the calculator's:

- a node's stake, from `observe_stake` at the round's start, and its stake
  once every move has counted, from the ledger's projection as far on as
  the longest wait (`future_stake`);
- what a job's tickets paid, from `observe` of its payer before and after
  them: a job its payer's funds cover in full settles its faces together
  (`apply_funded_faces`), any other face by face, each `redeem`;
- a round's fees by node (`round_fees`);
- what a claim minted, the ledger's LPT minted (`minted_total`) after it
  less before it (the last read, at the round's end or after a claim:
  nothing else mints);
- what a withdrawal paid, from the ledger's stored parts (`part`);
- a holder's bonds staying at each node (`staying_by_holder`) and the
  parts it may withdraw: the positive parts of each claim (`part_holders`)
  it has not withdrawn;
- the unbonded LPT a holder may withdraw now, from `withdraw_unbonded` on a
  copy of the ledger;
- what an operator with cash received in a round, its payout's
  `paid_micro_usdc` at the round's end less at the end of the round before,
  and its LPT on hand, its account's `lpt_wei` less all it has sold;
- the rounds a node may claim: of its ended rounds with fees and stake, not
  yet claimed, those whose claim the calculator takes on a probe of the
  ledger that shares its round snapshots, which do not change. One the
  calculator refuses CLAIM_EXPIRED is not asked again.

A node that enters later is the calculator's `register`, `grant_lpt` and
`bond` steps and each app's `fund` of an earmark toward it, in the round it
enters; a reward cut and a fee share are `set_cut` and `set_fee_share`, and
the view shows each as the last the calculator took, else the rulebook's
default. Offers, their changes and the cost of a switch are the
simulator's, and no ledger step: an offer is refused PRICE_NOT_ON_FACE off
its node's face, ALREADY_OFFERED for a capability it offers, and a
withdrawal NOT_OFFERED for one it does not.

What it assumes, against a run on a chain: a job settles in the round it
was sent; the jobs sent at once in a round all overlap, so an offer serves
as many of them as its capacity and refuses the rest `no_capacity`, booking
nothing, while jobs sent one after another never overlap; no latency, no
gas. Any other act on stake (bond, rebond, withdraw-fees) stops the run:
the fast world has no ledger step for it. A sale at the file's stated
price is the simulator's own and no ledger step: it receives
floor(lpt_wei x price / 10^18) micro-USDC. With buys on schedule a sale is
instead a `swap` of its LPT, a trade of the market step after the trader's.
With [buyback] buys = "on_schedule", every round's market step is the
calculator's buyback case (record.market_steps) at the fast way's times: the
seed at 0 and the poke at 1 in the setup round, and each round's step at
1 + n x 3,600 for its n-th round (one more after the last), the round's
tickets as jobs just before its buy, then each trade as a `swap` or `seed`
step, the buy, and a poke when the buy was refused. A trade receives what
the pool's reserves after it say it took out. A change announced in
[[announcements]] is the ledger's `announce` in the chain round of its file
round, and a group-1 change is the case's too.
Otherwise [buyback] is one buy after the rounds, as a live run makes after its
drain: the calculator's `buyback` case for every ticket the record settled,
then the file's seed of the pool, a poke and, one TWAP interval later, the
buy, all in the round after the last. What the case bought or refused, and
what the network held before and after, is run.json's `buyback`.
Either way, a buy that took effect and did not burn all it bought is also
the ledger's `buy` step in its chain round, so the claims and withdrawals
after it pay what R-28 gives, and its `credited` is the split of a ledger
`buy` step of what it bought (figures.credited). Under a candidate rule set
every buy that took effect is that step, and its `credited` is what the
run's own ledger credited in it, the LPT it bonded to each node among it: a
ledger made for the one step holds none of the fees it bonds by.
A node's address is published once it has an offer in force (at setup, at
its entry) and cleared once it has none, in the same step, and an app sees
only the offers of a node whose address is published; neither is a ledger
step, and there is no delay between a publication and its being seen.
A fault of [[faults]] changes no ledger step. A down node's offers are in
no view in its down rounds, so every route chooses among the other nodes,
and it decides nothing, as operator or as validator; since every job here
settles in the round it was sent, a stopped node holds no ticket and its
cohort is empty. A
stopped keeper cannot be shown: there are no blocks, and every rule counts
rounds started (R-18), so a late round changes no figure; its fault is
recorded with its length in blocks null.
A job its app's funds pay only in part books its whole price and keeps
what the calculator paid of it; the rest stays carried. A live signer
refuses such a job instead.
"""
from __future__ import annotations

import bisect
import copy
import dataclasses
import os

import figures
import record
import scenario
from world import SELL, VALIDATOR_ACTS, Job, NodeView, OfferView, RoundRead, StakeAct, Tally, View, addressing, fails

AUTHORITY = "G"  # the Parameters' authority, which announces [deployment]
# R-25's group numbers, by the names scenario.ADJUSTABLE gives them.
GROUPS = scenario.GROUP_NUMBERS
STAND_INS = ("Every ticket wins",
             "A job settles in the round it was sent",
             "Jobs sent at once in a round all overlap: an offer serves as many as its capacity, the first in the"
             " record's order, and refuses the rest; jobs sent one after another never overlap",
             "No latency and no gas",
             "An earmark of one ticket face for each node, beside the budget",
             "cost_micro_usdc, the file's assumed cost of a job",
             "A job its app's funds pay only in part books its whole price")
KEEPER_STAND_IN = ("A stopped keeper is not shown: without blocks a late round changes no figure, since every rule"
                   " counts rounds started (R-18) ([[faults]])")
TEST_FAULT = "LP2_SIMULATOR_TEST_FAULT"
# Acts on stake the fast world carries, as the calculator's ledger steps.
CARRIED = ("transfer", "claim", "withdraw-parts", "unbond", "withdraw-unbonded", *VALIDATOR_ACTS)
# A node's acts on its terms and offers the fast world carries: the first two as ledger steps.
OPERATED = ("set-cut", "set-fee-share", "offer", "withdraw-offer")
# Builder Core's failure kind for a job the node took payment for and whose
# runner then failed, as a live run records it from the launcher's answer
# (formats/README.md, "A node that serves badly").
RUNNER_FAILED = "runner_error"
# Ledger steps that change no holder's bonds.
READS = ("observe", "observe_stake", "redeem")


class FastWorldError(Exception):
    """An act the fast world has no ledger step for, or a calculator call it cannot use."""


class FastWorld:
    def __init__(self, s: scenario.Scenario):
        if os.environ.get(TEST_FAULT):
            raise FastWorldError(f"{TEST_FAULT} is a fault of a live node's advertised price; the fast world has none")
        if s.apps and not s.orchestrators:
            raise FastWorldError("the file has apps and no orchestrator: the calculator funds a payer only toward a node")
        self.s = s
        self.nodes = {o.name: o for o in s.orchestrators}
        # Each node's offers in force once it has entered, by capability: (price, capacity).
        self.offers: dict[str, dict[str, tuple[int, int]]] = {}
        calculate, parameters, defaults = figures.calculator(rules=s.candidate)
        # Each node's reward cut and fee share as the calculator last took them.
        self.terms = {o.name: [int(defaults["default_reward_cut_millionths"]), int(defaults["default_fee_share_millionths"])]
                      for o in s.orchestrators}
        # A buy is a ledger step (credit), which reads a supply: it is not compared, so it starts from none.
        self.ledger = figures.ledger({**({"authority": AUTHORITY} if s.deployment or s.announcements else {}),
                                      **({"lpt_supply_wei": "0"} if s.buyback else {})}, rules=s.candidate)
        self.steps = 0
        self.addressed: list[dict] = []   # address lines not yet given to the record
        self.counts_from = self.announce(calculate, parameters)
        setup = self.counts_from or 1
        self.setup(setup)
        # A bond counts from the round after the one it was made in.
        self.first = self.chain_round = setup + 1
        self.fees_by_round: dict[str, list[int]] = {o.name: [] for o in s.orchestrators}
        self.unclaimed: dict[str, list[int]] = {o.name: [] for o in s.orchestrators}
        self.claimed: dict[str, list[int]] = {o.name: [] for o in s.orchestrators}
        # Each holder's parts it may withdraw, every delegator's and each operator's acting on its cash: by
        # node, the claimed rounds, in order, whose stored part is above zero and that it has not withdrawn.
        # A stored part does not change.
        self.parts: dict[str, dict[str, list[int]]] = {d.name: {} for d in s.delegators}
        self.parts.update({o.name: {} for o in s.orchestrators if o.strategy == scenario.SHORT})
        # Each operator with cash: its payout's USDC paid to the last round's end, and the LPT it has sold.
        self.cash = {o.name: {"paid": 0, "sold_wei": 0} for o in s.orchestrators if o.cash_micro_usdc is not None}
        self.unbonded: set[str] = set()  # the holders with an unbond that succeeded
        self.withdrawable: tuple[int, dict[str, int]] | None = None
        self.public: tuple[int, dict[str, NodeView]] | None = None
        self.bonds_by_holder: dict[str, dict[str, int]] | None = None  # the ledger's, until a step may change them
        self.app_names = {a.name for a in s.apps}
        self.stake: dict[str, int] = {}
        self.begun = 0
        self.lpt_minted = 0  # the ledger's LPT minted, as last read: only a claim mints
        self.tally = Tally(self.nodes)
        # The validator role: the steps of the calculator's validators case so
        # far, each round's stakes for it, and each validator's own standing votes.
        self.validating = any(o.validator for o in s.orchestrators)
        self.vsteps: list[dict] = []
        self.vstakes: list[tuple[int, dict[str, int]]] = []
        self.votes: dict[str, dict[str, int]] = {o.name: {} for o in s.orchestrators if o.validator}
        # The validators case's last answer, kept for the state it was asked in
        # (the round, the stakes and the steps so far): (that state, members,
        # each node's score, each refused step's code).
        self.scored: tuple | None = None
        self.round_jobs()
        self.announced: list[dict] = []  # the authority's announce lines, for the buyback case
        self.traded: list[dict] = []  # the trade lines
        self.lines: list[dict] = []  # each ended chain round's tickets, as the case reads a round line
        self.market_read: dict | None = None
        self.bb: dict | None = None
        if s.on_schedule:
            self.bb = {"pool_usdc_micro_usdc": s.buyback.pool_usdc_micro_usdc,
                       "pool_lpt_wei": str(s.buyback.pool_lpt * scenario.LPT_WEI),
                       "split_millionths": figures.buyback_split(s.deployment, rules=s.candidate),
                       "held_before_micro_usdc": 0,
                       "steps": [self.where_step(a, None, setup, t) for a, t in (("seed", 0), ("poke", 1))],
                       "held_after_micro_usdc": 0}
            got = self.case()
            if got["refused"]:
                raise FastWorldError(f"the calculator refused the pool's seed or first poke: {got['refused']}")

    # --- the calculator -------------------------------------------------------

    def step(self, round_: int, action: str, **fields) -> dict | None:
        """One step of the run's ledger: its refusal or observation, or None."""
        self.steps += 1
        if action not in READS:
            self.bonds_by_holder = None
        try:
            return self.ledger.apply({"step": str(self.steps), "round": str(round_), "action": action, **fields})
        except ValueError as error:
            raise FastWorldError(f"the calculator refused the ledger: {error}") from None

    def funded_faces(self, round_: int, tickets: list[str], **face) -> None:
        """Identical faces its payer's funds cover in full, settled together:
        the ledger's state after them is that of one `redeem` step for each."""
        self.steps += 1
        try:
            self.ledger.apply_funded_faces({"step": str(self.steps), "round": str(round_), "action": "redeem", **face}, tickets)
        except ValueError as error:
            raise FastWorldError(f"the calculator refused the ledger: {error}") from None

    def claim_probe(self):
        """A copy of the ledger to ask claims of, so asking changes nothing.
        A claim reads the round snapshots, which no step changes once taken,
        and changes the minted LPT, the stored parts, the balances and the
        buyback's paid LPT; only those are copied."""
        probe = copy.copy(self.ledger)
        probe.refused, probe.observed, probe.paid = [], [], dict(self.ledger.paid)
        lpt = probe.lpt = copy.copy(self.ledger.lpt)
        lpt.bal, lpt.pots, lpt.minted = dict(lpt.bal), dict(lpt.pots), dict(lpt.minted)
        lpt.bought = copy.deepcopy(lpt.bought)
        return probe

    def announce(self, calculate, parameters) -> int | None:
        """[deployment]: the authority announces each changed group in round 1,
        in the run's ledger. The round they count from is the calculator's,
        read from a parameters case of the same announcements."""
        changes = scenario.announcements(self.s.deployment)
        if not changes:
            return None
        steps = [{"step": str(i), "round": "1", "action": "announce", "caller": AUTHORITY, "group": str(GROUPS[group]),
                  "values": [str(v) for v in values]} for i, (group, values) in enumerate(changes, 1)]
        out = calculate("parameters", {"authority": AUTHORITY, "steps": steps}, parameters, {})
        counts_from = {a["counts_from"] for a in out["announced"]}
        if out["refused"] or len(counts_from) != 1:
            raise FastWorldError(f"the calculator took the announcements of {self.s.deployment} as {out}")
        for x in steps:
            got = self.step(1, "announce", **{k: x[k] for k in ("caller", "group", "values")})
            if got:
                raise FastWorldError(f"the ledger refused the announcement {x}: {got}")
        return counts_from.pop()

    def setup(self, at: int) -> None:
        """Every node registered, the starting bonds, each app's budget as its
        deposit and an earmark of one face toward each node, in round `at`."""
        s = self.s
        starting = [o for o in s.orchestrators if o.enter_round == 1]
        for o in starting:
            self.step(at, "register", node=o.name)
            self.offers[o.name] = {x.capability: (x.price_micro_usdc, x.capacity) for x in o.offers}
        bonds = [(o.name, o.name, o.self_stake_lpt) for o in starting]
        bonds += [(d.name, d.start_on, d.lpt) for d in s.delegators]
        for holder, node, lpt in bonds:
            if lpt:
                wei = str(lpt * scenario.LPT_WEI)
                self.step(at, "grant_lpt", to=holder, amount_wei=wei)
                self.step(at, "bond", holder=holder, node=node, amount_wei=wei)
        for a in s.apps:
            for i, o in enumerate(starting):
                self.step(at, "fund", payer=a.name, deposit_micro_usdc=str(a.budget_micro_usdc if i == 0 else 0),
                          node=o.name, earmark_micro_usdc=str(o.face_micro_usdc))
        self.published = {o.name for o in starting if self.offers[o.name]}  # at setup, as registration: no line

    def readdress(self, round_: int) -> None:
        """Each node's address published or cleared as its offers now stand
        (world.addressing), and seen at once: in a run without a chain a node
        is published from its entry and cleared at its leave."""
        for n, act in addressing(self.published, self.offers, [o.name for o in self.s.orchestrators]):
            (self.published.add if act == "publish" else self.published.discard)(n)
            self.addressed.append(record.address_line(round_, n, act, None, None, round_))

    def address(self, round_: int) -> list[dict]:
        """The address lines of the file's round so far: each publication or
        clear its entries and acts on offers have made."""
        self.readdress(round_)
        out, self.addressed = self.addressed, []
        return out

    def enter(self, o: scenario.Orchestrator) -> list[tuple[StakeAct, dict]]:
        """A node entering in this round: `register`, its own LPT granted and
        bonded, an earmark of one face toward it for each app, and its
        offers. Each act with what came of it."""
        r = self.chain_round
        out = []
        got = self.step(r, "register", node=o.name)
        out.append((StakeAct(o.name, "register", {}), got))
        wei = o.self_stake_lpt * scenario.LPT_WEI
        self.step(r, "grant_lpt", to=o.name, amount_wei=str(wei))
        got = self.step(r, "bond", holder=o.name, node=o.name, amount_wei=str(wei))
        out.append((StakeAct(o.name, "bond", {"node": o.name, "amount_wei": wei}), got))
        for a in self.s.apps:
            self.step(r, "fund", payer=a.name, deposit_micro_usdc="0", node=o.name, earmark_micro_usdc=str(o.face_micro_usdc))
        self.offers[o.name] = {}
        done = [(act, {"outcome": "refused", "code": got["code"], "results": {}} if got else
                 {"outcome": "succeeded", "code": None, "results": {}}) for act, got in out]
        for x in o.offers:
            act = StakeAct(o.name, "offer", {"capability": x.capability, "price_micro_usdc": x.price_micro_usdc,
                                             "capacity": x.capacity})
            done.append((act, self.stake_act(act)))
        return done

    def run_record(self) -> dict:
        """What run.json records of the fast world's start."""
        keeper = [KEEPER_STAND_IN] if any(f.service == scenario.KEEPER_SERVICE for f in self.s.faults) else []
        return {"first_chain_round": self.first, "stand_ins": list(STAND_INS) + record.stand_ins(self.s) + keeper,
                "changed_parameters": (record.changed_parameters(self.s, self.counts_from) if self.counts_from else [])
                + record.calendar_parameters(self.s, self.first)}

    def round_jobs(self) -> None:
        self.settled: dict[str, dict[str, int]] = {}
        self.tickets: dict[str, dict[int, int]] = {}  # the round's tickets by node, {gross: count}
        self.minted: dict[str, int] = {}
        self.jobs = 0
        self.node_jobs: dict[str, int] = {}  # each node's jobs so far this round, for its failure draws

    def begin(self) -> None:
        """The round's start: each node's stake, as the calculator observed it."""
        r = self.chain_round
        if self.begun == r:
            return
        self.begun = r
        self.bonds_by_holder = None
        self.stake = {o.name: int(self.step(r, "observe_stake", node=o.name)["stake_wei"]) for o in self.s.orchestrators}
        if self.validating:
            self.vstakes.append((r, dict(self.stake)))

    def observe(self, targets) -> tuple[list[str], dict[str, int]]:
        """The calculator's members of the current round and the score of each
        target as the votes stand now, from the validators case so far."""
        members, scores, _ = self.validators_case()
        return members, {n: scores[n] for n in targets}

    def validators_case(self) -> tuple[list[str], dict[str, int], dict[str, str]]:
        """The calculator's validators case for the steps so far, observing
        every node at the current round: its members, each node's score, and
        each refused step's code. An observation changes nothing in the case,
        and a step's refusal follows from the steps before it alone, so one
        call answers every question asked of one state: it is made once for
        each state and kept."""
        state = (self.chain_round, len(self.vstakes), len(self.vsteps))
        if self.scored is None or self.scored[0] != state:
            names = [o.name for o in self.s.orchestrators]
            asked = [{"step": f"o{i}", "round": str(self.chain_round), "action": "observe", "target": n}
                     for i, n in enumerate(names)]
            out = figures.scores(self.vstakes, self.vsteps + asked, self.s.deployment, rules=self.s.candidate)
            seen = out["observed"][-len(asked):]
            self.scored = (state, sorted(seen[0]["members"], key=str.encode), {n: x["score"] for n, x in zip(names, seen)},
                         {x["step"]: x["code"] for x in out["refused"]})
        return self.scored[1:]

    # --- the world --------------------------------------------------------------

    def view(self, name: str) -> View:
        self.begin()
        if self.public is None or self.public[0] != self.chain_round:
            self.public = (self.chain_round, self.read_public())
        nodes = self.public[1]
        if name in self.parts:
            me = self.holder(name)
            if name in self.nodes:  # an operator acting on its cash: also its unbonded LPT it may withdraw
                me["withdrawable_wei"] = self.withdrawable_now(name)
            if name in self.votes:
                me.update(member=name in self.observe([])[0], votes=dict(self.votes[name]))
        elif name in self.votes:
            me = {"member": name in self.observe([])[0], "votes": dict(self.votes[name])}
        elif name in self.app_names:
            first = next(o for o in self.s.orchestrators if o.enter_round == 1)
            seen = self.step(self.chain_round, "observe", payer=name, node=first.name)
            me = {"deposit_micro_usdc": int(seen["deposit_micro_usdc"])}
        else:
            me = {}
        return View(self.chain_round - self.first + 1, nodes, me)

    def read_public(self) -> dict[str, NodeView]:
        """Every node at the round's start: its offers, its fees in each ended
        round, its stake now and once every move has counted, and the rounds
        it may claim and has claimed. Its stake once every move has counted
        and the rounds it may claim are read only when a strategy in the
        file acts on them, the second on a probe of the ledger, so asking
        changes nothing."""
        r, s = self.chain_round, self.s
        due, claimable = dict(self.stake), {o.name: () for o in s.orchestrators}
        moving = any(d.strategy != "hold" for d in s.delegators)
        claiming = any(o.strategy != "hold" for o in s.orchestrators) and any(self.unclaimed.values())
        if claiming:
            probe = self.claim_probe()
            for o in s.orchestrators:
                took, expired = [], set()
                for earned in self.unclaimed[o.name]:
                    got = probe.apply({"step": "probe", "round": str(r), "action": "claim", "caller": o.name,
                                       "node": o.name, "earned_round": str(earned), "score": str(figures.SCORE)})
                    if got is None:
                        took.append(earned)
                    elif got["code"] == "CLAIM_EXPIRED":
                        expired.add(earned)
                self.unclaimed[o.name] = [e for e in self.unclaimed[o.name] if e not in expired]
                claimable[o.name] = tuple(took)
        if moving:
            later = self.ledger.future_stake(r + scenario.MOST_ROUNDS + 1)
            due = {o.name: later.get(o.name, 0) for o in s.orchestrators}
        down = {o.name for o in s.orchestrators if s.down(o.name, r - self.first + 1)}
        return {o.name: NodeView({} if o.name in down or o.name not in self.published else
                                 {c: OfferView(p, k) for c, (p, k) in self.offers[o.name].items()},
                                 (self.fees_by_round[o.name] or [0])[-1], self.stake[o.name], due[o.name],
                                 tuple(self.fees_by_round[o.name]), claimable[o.name], tuple(self.claimed[o.name]),
                                 *self.terms[o.name], jobs_sent_by_round=self.tally.of(o.name)[0],
                                 jobs_failed_by_round=self.tally.of(o.name)[1])
                for o in s.orchestrators if o.name in self.offers}

    def holder(self, name: str) -> dict:
        """A delegator's own: its bond staying at each node, and each node's
        claimed rounds whose part it has not withdrawn and is above zero."""
        if self.bonds_by_holder is None:
            self.bonds_by_holder = self.ledger.staying_by_holder()
        mine = self.bonds_by_holder.get(name, {})
        parts = self.parts[name]
        due = {node: list(parts[node]) for node in sorted(parts, key=str.encode) if parts[node]}
        return {"bonds_wei": {n: mine[n] for n in self.nodes if n in mine}, "parts_due": due}

    def withdrawable_now(self, name: str) -> int:
        """The unbonded LPT a holder may withdraw now: what the calculator's
        withdraw_unbonded would give it, on one copy of the ledger a round."""
        if name not in self.unbonded:
            return 0
        r = self.chain_round
        if self.withdrawable is None or self.withdrawable[0] != r:
            probe, out = copy.deepcopy(self.ledger), {}
            for holder in sorted(self.unbonded, key=str.encode):
                before = int(probe.result()["lpt_wei"][holder])
                got = probe.apply({"step": "probe", "round": str(r), "action": "withdraw_unbonded", "holder": holder})
                out[holder] = 0 if got else int(probe.result()["lpt_wei"][holder]) - before
            self.withdrawable = (r, out)
        return self.withdrawable[1][name]

    def apply(self, act: Job) -> dict:
        """A job as k redeem steps of its node's face: its outcome, the
        calculator's first refusal code, and what it booked (its price, when
        anything of it was paid). What each ticket paid is the payer's funds
        toward the node, observed before and after them: faces its funds
        cover in full settle together, and any other face by itself. A job the node's
        failure draw fails is paid and then refused RUNNER_FAILED."""
        if not isinstance(act, Job):
            raise FastWorldError(f"{act!r}: the fast world has no ledger step for this act")
        if act.to is None:
            return {"outcome": "refused", "code": "no_offering", "booked_micro_usdc": 0}
        self.node_jobs[act.to] = self.node_jobs.get(act.to, 0) + 1
        done = self.job(act, self.node_jobs[act.to])
        self.tally.job(act.to, done)
        return done

    def job(self, act: Job, nth: int) -> dict:
        """The node's nth job of the round."""
        self.begin()
        face = self.nodes[act.to].face_micro_usdc
        faces, rest = divmod(act.price_micro_usdc, face)
        if rest or not faces:
            raise FastWorldError(f"{act.who}'s job to {act.to} at {act.price_micro_usdc} is not whole faces of {face}")
        r = self.chain_round
        self.jobs += 1

        def funds() -> int:
            seen = self.step(r, "observe", payer=act.who, node=act.to)
            return int(seen["deposit_micro_usdc"]) + int(seen["claimable_micro_usdc"])
        before, paid, code = funds(), 0, None
        counts = self.tickets.setdefault(act.to, {})
        ticket = f"{act.who}/{r}/{self.jobs}/"
        whole = min(faces, before // face) if faces > 1 else 0
        if whole > 1:
            self.funded_faces(r, [f"{ticket}{i}" for i in range(whole)], payer=act.who, node=act.to,
                              created_round=str(r), face_micro_usdc=str(face))
            counts[face] = counts.get(face, 0) + whole
            paid, before = whole * face, before - whole * face
        for i in range(whole if whole > 1 else 0, faces):
            got = self.step(r, "redeem", ticket=f"{ticket}{i}", payer=act.who, node=act.to,
                            created_round=str(r), face_micro_usdc=str(face))
            code = code or (got or {}).get("code")
            after = funds()
            if before - after:
                counts[before - after] = counts.get(before - after, 0) + 1
            paid, before = paid + before - after, after
        mine = self.settled.setdefault(act.who, {})
        mine[act.to] = mine.get(act.to, 0) + paid
        if not code and fails(self.s, act.to, r - self.first + 1, nth):
            code = RUNNER_FAILED
        return {"outcome": "refused" if code else "succeeded", "code": code,
                "booked_micro_usdc": act.price_micro_usdc if paid else 0}

    def apply_at_once(self, acts: list[Job]) -> list[dict]:
        """The round's jobs sent at once, in the order given: for each node and
        capability, the first as many as the offer's capacity are done as
        `apply` does them, and the rest are refused `no_capacity`, booking 0."""
        taken: dict[tuple[str, str], int] = {}
        out = []
        for act in acts:
            if act.to is not None:
                key = (act.to, act.capability)
                taken[key] = taken.get(key, 0) + 1
                capacity = self.offers[act.to][act.capability][1]
                if taken[key] > capacity:
                    out.append({"outcome": "refused", "code": "no_capacity", "booked_micro_usdc": 0})
                    self.node_jobs[act.to] = self.node_jobs.get(act.to, 0) + 1  # sent to the node: counted and seen
                    self.tally.job(act.to, out[-1])
                    continue
            out.append(self.apply(act))
        return out

    def apply_all(self, acts: dict[str, list]) -> dict[str, list[dict]]:
        """Each participant's acts on stake, in the order given, as ledger steps.
        Acts that are all opt-ins and votes go to the validators case together."""
        if all(isinstance(a, StakeAct) and a.act in VALIDATOR_ACTS for mine in acts.values() for a in mine):
            return self.validator_acts(acts)
        return {who: [self.stake_act(a) for a in mine] for who, mine in acts.items() if mine}

    def stake_act(self, act: StakeAct) -> dict:
        """One act on stake as its ledger step: succeeded, or refused with the
        calculator's code. A claim's mint is the ledger's LPT minted after it
        less before; a withdrawal's LPT is the sum of the stored parts it names."""
        if not isinstance(act, StakeAct) or act.act not in CARRIED + OPERATED:
            raise FastWorldError(f"{act!r}: the fast world has no ledger step for this act")
        r, a, results = self.chain_round, act.args, {}
        if act.act in VALIDATOR_ACTS:
            return self.validator_act(act)
        if act.act in ("offer", "withdraw-offer"):
            return self.offer(act)
        if act.act in ("set-cut", "set-fee-share"):
            value = a["cut_millionths"] if act.act == "set-cut" else a["kept_millionths"]
            field = "cut_millionths" if act.act == "set-cut" else "kept_millionths"
            got = self.step(r, act.act.replace("-", "_"), caller=act.who, node=a["node"], **{field: str(value)})
            if got is None:
                self.terms[a["node"]][act.act == "set-fee-share"] = value
        elif act.act == "transfer":
            got = self.step(r, "transfer", holder=act.who, **{"from": a["from"]}, to=a["to"], amount_wei=str(a["amount_wei"]))
        elif act.act == "unbond":
            got = self.step(r, "unbond", holder=act.who, node=a["node"], amount_wei=str(a["amount_wei"]))
            if got is None:
                self.unbonded.add(act.who)
                self.withdrawable = None
        elif act.act == "withdraw-unbonded":
            got = self.step(r, "withdraw_unbonded", holder=act.who)
            self.withdrawable = None
        elif act.act == "claim":
            score = self.observe([a["node"]])[1][a["node"]] if self.validating else figures.SCORE
            got = self.step(r, "claim", caller=act.who, node=a["node"], earned_round=str(a["earned_round"]),
                            score=str(score))
            if got is None:
                results["score"] = score
                before, self.lpt_minted = self.lpt_minted, self.ledger.minted_total()
                results["minted_wei"] = self.lpt_minted - before
                self.minted[a["node"]] = self.minted.get(a["node"], 0) + results["minted_wei"]
                self.claimed[a["node"]].append(a["earned_round"])
                self.unclaimed[a["node"]].remove(a["earned_round"])
                for holder in self.ledger.part_holders(a["node"], a["earned_round"]):
                    if holder in self.parts:
                        bisect.insort(self.parts[holder].setdefault(a["node"], []), a["earned_round"])
        else:
            rounds = list(a["earned_rounds"])
            parts = [self.ledger.part(act.who, a["node"], e) for e in rounds]
            got = self.step(r, "withdraw_parts", holder=act.who, node=a["node"], rounds=[str(e) for e in rounds])
            if got is None:
                results["received_wei"] = sum(p["amount_wei"] for p in parts)
                if act.who in self.parts:
                    self.parts[act.who][a["node"]] = [e for e in self.parts[act.who].get(a["node"], []) if e not in rounds]
        if got is not None:
            return {"outcome": "refused", "code": got["code"], "results": {}}
        return {"outcome": "succeeded", "code": None, "results": results}

    def sell(self, r: int, act: StakeAct) -> dict:
        """A sale of whole LPT at the file's stated price, at the market step:
        no pool trade and no ledger step. Its line; a sale that would receive
        nothing stops the run."""
        if act.act != SELL or act.who not in self.cash:
            raise FastWorldError(f"{act!r}: only an operator with cash sells, at the file's stated price")
        price = self.s.lpt_price_micro_usdc
        out = act.args["lpt_wei"] * price // scenario.LPT_WEI
        if not out:
            raise record.RecordError(f"{act.who}'s sale of {act.args['lpt_wei']} wei of LPT in round {r} would receive nothing")
        self.cash[act.who]["sold_wei"] += act.args["lpt_wei"]
        return record.sell_line(r, act, price, out)

    def announce_group(self, a: scenario.Announcement) -> dict:
        """The authority's announcement of one group in this chain round, as
        the ledger's `announce`: succeeded, or refused with its code."""
        self.begin()
        got = self.step(self.chain_round, "announce", caller=AUTHORITY, group=str(GROUPS[a.group]),
                        values=[str(v) for v in a.values])
        line = record.announce_line(a, "refused" if got else "succeeded", got and got.get("code"))
        self.announced.append(line)
        return {"outcome": line["outcome"], "code": line.get("code")}

    # --- faults ------------------------------------------------------------------

    def fault(self, r: int, f: scenario.Fault, act: str) -> None:
        """Step 1: a fault begins or ends. It changes no ledger step; a down
        node's offers leave the views (read_public)."""
        self.begin()

    def fault_record(self) -> list[dict]:
        """run.json's faults: each node's chain rounds, with no blocks and an
        empty cohort; each keeper fault with no blocks and no length."""
        out = []
        for f in self.s.faults:
            if f.service == scenario.NODE_SERVICE:
                out.append({"service": f.service, "node": f.node, "from_round": f.from_round, "back_round": f.back_round,
                            "stopped_chain_round": self.first + f.from_round - 1,
                            "started_chain_round": self.first + f.back_round - 1, "stopped_block": None,
                            "started_block": None, "candidates": 0, "dropped": [], "cohort": [], "by_state": {}})
            else:
                out.append({"service": f.service, "from_round": f.from_round,
                            "stopped_chain_round": self.first + f.from_round - 1, "stopped_block": None,
                            "started_block": None, "length_blocks": None, "late_blocks": None})
        return out

    # --- the market step, with buys on schedule ---------------------------------------

    @staticmethod
    def where_step(action: str, round_: int | None, chain_round: int, time: int) -> dict:
        step = {"action": action, "round": round_, "chain_round": chain_round, "time": time, "block": None, "index": None,
                "refused": None, "bought": None}
        if action == "buy":
            step["tickets_before"] = {}
        return step

    def case(self, current: dict | None = None) -> dict:
        """The calculator's buyback case for the steps so far, with `current`,
        this round's tickets, as the case reads a round line."""
        run = {"buyback": self.bb, "first_chain_round": self.first}
        lines = self.lines + ([current] if current else [])
        self.steps_now = record.market_steps(self.s, run, self.announced + self.traded, lines)
        try:
            return record.case_figures(self.s, self.steps_now)
        except ValueError as error:
            raise FastWorldError(f"the calculator refused the market step: {error}") from None

    def market(self, r: int | None, trades: list[tuple[str, scenario.Trade]], sales: list[StakeAct] | tuple = ()
               ) -> list[dict]:
        """Step 6: the trades, then the operators' sales to the pool, each a
        `swap` of its LPT with its reason last, then one buy, and a poke when
        it was refused, at 1 + n x 3,600 for the run's n-th round. The
        trades' and sales' lines; the round's `market` is kept for its read.
        A sale that would receive nothing stops the run, as a trade does: the
        calculator refuses it."""
        self.begin()
        c = self.chain_round
        t = 1 + (c - self.first + 1) * int(figures.calculator(rules=self.s.candidate)[2]["buyback_twap_seconds"])
        current = {"chain_round": c, "orchestrators": {n: {"tickets_micro_usdc": {str(g): k for g, k in x.items()}}
                                                       for n, x in self.tickets.items()}}
        lines = []
        if any(act.act != SELL or act.who not in self.cash for act in sales):
            raise FastWorldError(f"{sales!r}: only an operator with cash sells, its LPT to the pool")
        for who, trade in [*trades, *((a.who, scenario.Trade(r, "swap", lpt_wei=a.args["lpt_wei"])) for a in sales)]:
            line = record.trade_line(r, who, trade, {"chain_round": c, "time": t, "block": None, "index": None}, {})
            self.traded.append(line)
            lines.append(line)
        sold = list(zip(sales, lines[len(trades):]))
        buy = self.where_step("buy", r, c, t)
        buy["tickets_before"] = {str(g): k for g, k in sorted(self.flat_tickets().items())}
        self.bb["steps"].append(buy)
        got = self.case(current)
        at = len(self.bb["steps"])
        self.receive(lines, got)
        for act, line in sold:
            line["reason"] = act.reason
            self.cash[act.who]["sold_wei"] += act.args["lpt_wei"]
        self.fill(buy, at, got)
        self.credit(buy)
        if buy["refused"] is not None:
            poke = self.where_step("poke", r, c, t)
            self.bb["steps"].append(poke)
            got = self.case(current)
            self.fill(poke, at + 1, got)
        self.market_read = record.market_of(self.s, self.steps_now, at)
        self.bb["held_after_micro_usdc"] = self.market_read["held_micro_usdc"]
        return lines

    def flat_tickets(self) -> dict[int, int]:
        out: dict[int, int] = {}
        for x in self.tickets.values():
            for g, k in x.items():
                out[g] = out.get(g, 0) + k
        return out

    def receive(self, lines: list[dict], got: dict) -> None:
        """What each swap received, from the case (record.trade_received)."""
        for line in lines:
            if line["act"] == "swap":
                line.update(record.trade_received(self.steps_now, got, self.traded.index(line) + 1, line))

    @staticmethod
    def fill(step: dict, at: int, got: dict) -> None:
        label = f"{step['action']}-{at}"
        refused = {x["step"]: x for x in got["refused"]}
        bought = {x["step"]: x for x in got["bought"]}
        if label in refused:
            step["refused"] = record.refusal(refused[label])
        elif label in bought:
            step["bought"] = {k: int(bought[label][k]) if k.endswith("micro_usdc") else str(bought[label][k])
                              for k in record.BOUGHT}

    def credit(self, buy: dict) -> None:
        """A buy that took effect and did not burn all it bought: where the
        rest went, `credited`, the calculator's ledger `buy` step under the
        run's split (figures.credited); and the buy a step of the run's
        ledger in its chain round, so the claims and withdrawals after it pay
        what R-28 gives. Under a candidate, `credited` is what the run's
        ledger credited in that step, its bonds by node among it
        (figures.credited_by): what a buy bonds follows from the fees before it."""
        got = buy["bought"]
        if buy["refused"] is not None or not got:
            return
        if self.s.candidate is not None:
            refused, buy["credited"] = figures.credited_by(
                self.ledger, buy["chain_round"], lambda: self.step(buy["chain_round"], "buy", lpt_wei=str(got["lpt_out_wei"]),
                                                                   usdc_micro_usdc=str(got["usdc_in_micro_usdc"])),
                rules=self.s.candidate)
            if refused:
                raise FastWorldError(f"the calculator's ledger refused the buy of chain round {buy['chain_round']}: {refused}")
            return
        credited = figures.credited(int(got["lpt_out_wei"]), tuple(sorted(self.s.deployment.items())),
                                    rules=self.s.candidate)
        if credited is None:
            return
        buy["credited"] = credited
        refused = self.step(buy["chain_round"], "buy", usdc_micro_usdc=str(got["usdc_in_micro_usdc"]),
                            lpt_wei=str(got["lpt_out_wei"]))
        if refused:
            raise FastWorldError(f"the calculator's ledger refused the buy of chain round {buy['chain_round']}: {refused}")

    def offer(self, act: StakeAct) -> dict:
        """An offer or its withdrawal, the simulator's own: no ledger step."""
        mine, a = self.offers[act.who], act.args
        code = None
        if act.act == "withdraw-offer":
            code = None if mine.pop(a["capability"], None) else "NOT_OFFERED"
        elif a["capability"] in mine:
            code = "ALREADY_OFFERED"
        else:
            try:
                scenario.on_face(a["price_micro_usdc"], self.nodes[act.who].face_micro_usdc, act.who, a["capability"])
                mine[a["capability"]] = (a["price_micro_usdc"], a["capacity"])
            except scenario.ScenarioError as refused:
                code = refused.code
        return {"outcome": "refused" if code else "succeeded", "code": code, "results": {}}

    def validator_act(self, act: StakeAct) -> dict:
        """An opt-in or a vote as a step of the validators case: succeeded, or
        refused with the calculator's code. A refused step stays in the case,
        where it changes nothing."""
        return self.validator_acts({act.who: [act]})[act.who][0]

    def validator_acts(self, acts: dict[str, list[StakeAct]]) -> dict[str, list[dict]]:
        """Opt-ins and votes, in the order given, as steps of the validators
        case, asked of it once: a step's refusal follows from the steps
        before it alone, so each act's outcome is the one it would have had
        asked by itself."""
        labels = []
        for who, mine in acts.items():
            for act in mine:
                label = f"v{len(self.vsteps) + 1}"
                step = {"step": label, "round": str(self.chain_round), "action": act.act.replace("-", "_"),
                        "node": act.args["node"]}
                if act.act == "vote":
                    step.update(target=act.args["target"], score=str(act.args["score"]))
                self.vsteps.append(step)
                labels.append(label)
        refused = self.validators_case()[2] if labels else {}
        out: dict[str, list[dict]] = {}
        at = iter(labels)
        for who, mine in acts.items():
            for act in mine:
                label = next(at)
                if label in refused:
                    out.setdefault(who, []).append({"outcome": "refused", "code": refused[label], "results": {}})
                    continue
                if act.act == "vote":
                    self.votes[act.who][act.args["target"]] = act.args["score"]
                out.setdefault(who, []).append({"outcome": "succeeded", "code": None, "results": {}})
        return out

    def buy_back(self, rounds: list[dict]) -> dict | None:
        """[buyback]: the seed, a poke and one buy, in the round after the
        last, as the calculator's buyback case gives them for the record's
        tickets (record.buyback_steps): run.json's `buyback`, or None."""
        b = self.s.buyback
        if b is None:
            return None
        if self.bb is not None:
            return self.bb
        twap = int(figures.calculator(rules=self.s.candidate)[2]["buyback_twap_seconds"])
        steps = [{"action": a, "chain_round": self.chain_round, "time": t, "refused": None, "bought": None}
                 for a, t in (("seed", 0), ("poke", 1), ("buy", 1 + twap))]
        out = {"pool_usdc_micro_usdc": b.pool_usdc_micro_usdc, "pool_lpt_wei": str(b.pool_lpt * scenario.LPT_WEI),
               "split_millionths": figures.buyback_split(self.s.deployment, rules=self.s.candidate),
               "held_before_micro_usdc": 0, "steps": [],
               "held_after_micro_usdc": 0}
        case = lambda: record.case_figures(self.s, record.buyback_steps(rounds, out, self.announced, self.first))  # noqa: E731
        out["held_before_micro_usdc"] = case()["held_micro_usdc"]
        out["steps"] = steps
        calc = case()
        bought = {x["step"]: x for x in calc["bought"]}
        refused = {x["step"]: x for x in calc["refused"]}
        for i, x in enumerate(steps, 1):
            label = f"{x['action']}-{i}"
            if label in refused:
                x["refused"] = {"code": refused[label]["code"],
                                **({"args": [str(a) for a in refused[label]["args"]]} if refused[label].get("args") else {})}
            elif label in bought:
                got = bought[label]
                x["bought"] = {k: int(got[k]) if k.endswith("micro_usdc") else str(got[k]) for k in record.BOUGHT}
                self.credit(x)
        out["held_after_micro_usdc"] = calc["held_micro_usdc"]
        return out

    def cash_read(self, out: dict) -> dict[str, dict[str, int]]:
        """Each operator with cash at the round's end, from the ledger's
        result: its payout's USDC paid in the round, and its LPT on hand. The
        calculator has no narrower read of these, so the whole result is read
        once a round, and only in a file that keeps an operator's cash."""
        read = {}
        for n, x in self.cash.items():
            paid = int(out["paid_micro_usdc"].get(n, 0))  # its payout is its node's own name
            read[n] = {"received": paid - x["paid"], "lpt_wei": int(out.get("lpt_wei", {}).get(n, 0)) - x["sold_wei"]}
            x["paid"] = paid
        return read

    def explored(self, last: bool = False) -> list[tuple[int, dict]]:
        """No explorer: no figures of it."""
        return []

    def end_round(self) -> RoundRead:
        """The round as the calculator's ledger holds it: its fees by node,
        each node's stake at its start, and its jobs' tickets, which must add
        up to its fees."""
        self.begin()
        r = self.chain_round
        self.lpt_minted = self.ledger.minted_total()
        fees = {n: v for n, v in self.ledger.round_fees(r).items() if v}
        if {n: sum(g * c for g, c in t.items()) for n, t in self.tickets.items() if t} != fees:
            raise FastWorldError(f"chain round {r}: the jobs' tickets do not add up to the round's fees")
        read = RoundRead(r, fees, self.stake, self.settled, minted_wei=self.minted, tickets_micro_usdc=self.tickets,
                         market=self.market_read, offers={n: dict(v) for n, v in self.offers.items()},
                         cash=self.cash_read(self.ledger.result()) if self.cash else None)
        if self.bb is not None:
            self.lines.append({"chain_round": r, "orchestrators": {n: {"tickets_micro_usdc": {str(g): k for g, k in x.items()}}
                                                                   for n, x in self.tickets.items()}})
        self.market_read = None
        if self.validating:
            members, scores = self.observe([o.name for o in self.s.orchestrators])
            pay = figures.validator_pay(r, {m: self.stake[m] for m in members}, self.s.in_force(r - self.first + 1),
                                        rules=self.s.candidate)
            read = dataclasses.replace(read, scores=scores, members=members, validator_pay=pay)
        self.tally.end_round()
        for o in self.s.orchestrators:
            self.fees_by_round[o.name].append(fees.get(o.name, 0))
            if fees.get(o.name) and self.stake[o.name]:
                self.unclaimed[o.name].append(r)
        self.round_jobs()
        self.chain_round = r + 1
        return read
