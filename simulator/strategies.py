"""What each participant decides: one function, decide(view, draw) -> acts,
the same code in every way of running. A route or strategy is a name the
scenario gives; ROUTES and STRATEGIES hold each one this simulator has.

Standard library only; it reads nothing but the view and the draw.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import dataclasses

import scenario
from world import SELL, Job, StakeAct, View


def lowest_price(view: View, capability: str, job: int, draw, app=None) -> tuple[str, int] | None:
    """The node offering the capability at the lowest price, and that price;
    of equal prices, the name first in byte order. None when no node offers
    it. It takes no draw."""
    offers = [(node.offers[capability].price_micro_usdc, name.encode(), name)
              for name, node in view.nodes.items() if capability in node.offers]
    if not offers:
        return None
    price, _, name = min(offers)
    return name, price


def stake_weighted(view: View, capability: str, job: int, draw, app=None) -> tuple[str, int] | None:
    """A node offering the capability, chosen with chance in proportion to its
    stake in the view, and its price: the offering nodes in byte order of
    name, their stakes summed in that order, and the first whose running sum
    exceeds the point floor(draw x total / 2^64), the draw's purpose being
    `route/<capability>/<job>`. A draw is below 2^64, so the point is below
    the total, whatever the total. When every offering node has zero stake,
    lowest_price. None when no node offers it."""
    nodes = sorted(((name.encode(), name, node) for name, node in view.nodes.items() if capability in node.offers))
    total = sum(node.stake_wei for _, _, node in nodes)
    if total == 0:
        return lowest_price(view, capability, job, draw)
    point = draw(f"route/{capability}/{job}") * total >> 64
    for _, name, node in nodes:
        if point < node.stake_wei:
            return name, node.offers[capability].price_micro_usdc
        point -= node.stake_wei
    raise AssertionError("a point below the total falls on a node")


def lowest_price_with_capacity(view: View, capability: str, job: int, draw, app=None) -> tuple[str, int] | None:
    """For an app that sends at once: the offering nodes by price, of equal
    prices the name first in byte order, each taking as many of the round's
    jobs of the capability as its advertised capacity, in turn; job i goes to
    the first node whose capacity, summed with those before it, is at least
    i. A job beyond all of it goes where lowest_price sends it. For an app
    that sends one after another, lowest_price: each job is alone at the
    node. It takes no draw."""
    if app is None or app.send != scenario.AT_ONCE:
        return lowest_price(view, capability, job, draw)
    offers = sorted((node.offers[capability].price_micro_usdc, name.encode(), name, node.offers[capability].capacity)
                    for name, node in view.nodes.items() if capability in node.offers)
    room = 0
    for price, _, name, capacity in offers:
        room += capacity
        if job <= room:
            return name, price
    return lowest_price(view, capability, job, draw)


def stay_with_last(view: View, capability: str, job: int, draw, app=None) -> tuple[str, int] | None:
    """The node the app last paid for the capability (`me`'s `last_paid`, the
    node of its latest job of the capability that booked a payment), at its
    price, while that node still offers it; otherwise the app's first_route,
    with that route's draws."""
    last = view.me.get("last_paid", {}).get(capability)
    node = view.nodes.get(last)
    if node is not None and capability in node.offers:
        return last, node.offers[capability].price_micro_usdc
    return ROUTES[app.first_route](view, capability, job, draw, app)


ROUTES = {"lowest_price": lowest_price, "stake_weighted": stake_weighted,
          "lowest_price_with_capacity": lowest_price_with_capacity, scenario.STAY: stay_with_last}


def decide(app: scenario.App, view: View, draw) -> list[Job]:
    """An app's jobs for the round: for each capability of the demand in
    force in the view's round, in the file's order, the jobs that demand and
    the draw give, each to the node its route names for that job (the
    round's jobs of a capability numbered from 1). `draw(purpose)` is the
    app's draw for the round. A gateway app's demand counts tasks: its route
    names one node for each task, as for a job, and the task is its `steps`
    jobs to that node, steps 1 to `steps`."""
    route = ROUTES[app.route]
    steps = range(1, app.steps + 1) if app.via == scenario.GATEWAY else (0,)
    acts = []
    for capability in app.demand_at(view.round):
        for job in range(1, scenario.jobs(app, capability, view.round, draw) + 1):
            to, price = route(view, capability, job, draw, app) or (None, 0)
            acts += [Job(app.name, capability, to, price, step) for step in steps]
    return acts


def hold(participant, view: View, draw) -> list:
    """A participant that keeps what it has: it does nothing."""
    return []


def by_name(names) -> list[str]:
    return sorted(names, key=str.encode)


def parts(d: scenario.Delegator, view: View) -> list[StakeAct]:
    """Withdraw the parts due: for each node, in byte order of its name, one
    withdraw-parts naming every earning round whose part is due, oldest first."""
    due = view.me.get("parts_due", {})
    return [StakeAct(d.name, "withdraw-parts", {"node": n, "earned_rounds": sorted(due[n])})
            for n in by_name(due) if due[n]]


def follow_fees(d: scenario.Delegator, view: View, draw) -> list[StakeAct]:
    """Moves stake toward the node whose fee share is above its stake share,
    where a staked LPT earns more (R-08), a holder's share of the excess at a time.

    A node's fees are its fees summed over the last fee_rounds ended rounds
    (all the ended rounds there are, when fewer); with F the nodes' fees
    together and S their stake due, a node's target is floor(fees × S / F)
    and its gap the target less its stake due. The
    destination is the node of largest gap, of equal gaps the name first in
    byte order; with F or S zero, or no gap above zero, nothing moves. From
    each node whose gap is below zero, in byte order, where the holder has a
    bond b staying, it transfers floor(b × min(-gap, destination's gap) /
    stake due), floored to whole LPT, when that is not zero. Were every
    holder at that node to do the same, the node would lose at most its
    excess, so a crowd seeing the same view does not overshoot; stake due
    counts the moves in flight, so a move is not made twice. A move is made
    only when it gains least_gain_millionths, and placing says where it goes
    (toward())."""
    fees = {n: sum(v.fees_by_round_micro_usdc[-d.option("fee_rounds"):]) for n, v in view.nodes.items()}
    return parts(d, view) + toward(d, view, fees)


def wander(d: scenario.Delegator, view: View, draw) -> list[StakeAct]:
    """Moves at random: when draw("wander") mod 10^6 is below its
    chance_millionths, it transfers its whole bond staying at the node where
    it has most (of equal bonds the name first in byte order) to another
    node: of the others in byte order, the one at draw("wander/to") mod
    their number."""
    acts = parts(d, view)
    if draw("wander") % scenario.MILLION >= d.option("chance_millionths"):
        return acts
    bonds = {n: b for n, b in view.me.get("bonds_wei", {}).items() if b}
    if not bonds:
        return acts
    frm = min(bonds, key=lambda n: (-bonds[n], n.encode()))
    others = [n for n in by_name(view.nodes) if n != frm]
    if others:
        to = others[draw("wander/to") % len(others)]
        acts.append(StakeAct(d.name, "transfer", {"from": frm, "to": to, "amount_wei": bonds[frm]}))
    return acts


def follow_yield(d: scenario.Delegator, view: View, draw) -> list[StakeAct]:
    """follow_fees, with each node's fees counted as its holders would be paid
    for them: in each of the last yield_rounds ended rounds (all there are,
    when fewer), its fees times its score of that round, summed, times what
    its reward cut as it stands leaves its holders (10^6 less the cut). The
    targets, gaps and transfers are follow_fees' for those weights. So stake
    leaves a node scored down or keeping its whole reward, and goes where a
    staked LPT is paid most (R-08, R-11, R-24). It reads no fee share: what a
    holder gets in USDC is not weighed against LPT."""
    acts = parts(d, view)
    k = d.option("yield_rounds")
    weight = {n: sum(f * s for f, s in zip(v.fees_by_round_micro_usdc[-k:], v.scores_by_round_millionths[-k:]))
              * (scenario.MILLION - v.cut_millionths) for n, v in view.nodes.items()}
    return acts + toward(d, view, weight)


def toward(d: scenario.Delegator, view: View, weight: dict[str, int]) -> list[StakeAct]:
    """follow_fees' moves for any weights: each node's target is floor(weight
    x S / W), with W the weights together and S the stakes due together, and
    its gap the target less its stake due; nothing when W or S is 0.

    A move from node f to node t is made only when t pays at least
    least_gain_millionths more per staked LPT than f: weight[t] x due[f] x
    10^6 >= weight[f] x due[t] x (10^6 + least gain). At 0 every move below
    passes, since t's gap is above 0 and f's below.

    placing `largest_gap`: to the node of largest gap, of equal gaps the name
    first in byte order, from each node f of gap below 0 where it has a bond
    b, floor(b x min(-gap f, gap t) / due f). placing `spread`: from each
    such f to each node t of gap above 0, in byte order, floor(b x (-gap f)
    x gap t / (due f x E)), E the negative gaps' sizes summed. Each is floored
    to whole LPT and made when not 0. Under spread a crowd at f that looks
    together sends t at most its gap and takes from f at most its excess;
    under largest_gap several sources may each send the one node its gap."""
    due = {n: v.stake_due_wei for n, v in view.nodes.items()}
    total, total_stake = sum(weight.values()), sum(due.values())
    if not total or not total_stake:
        return []
    gap = {n: weight[n] * total_stake // total - due[n] for n in view.nodes}
    least_gain = scenario.MILLION + d.option("least_gain_millionths")

    def gains(frm: str, to: str) -> bool:
        return weight[to] * due[frm] * scenario.MILLION >= weight[frm] * due[to] * least_gain

    bonds = view.me.get("bonds_wei", {})
    sources = [f for f in by_name(bonds) if gap.get(f, 0) < 0 and bonds[f]]
    if d.option("placing") == SPREAD:
        excess = sum(-g for g in gap.values() if g < 0)
        pairs = [(f, t, bonds[f] * -gap[f] * gap[t] // (due[f] * excess))
                 for f in sources for t in by_name(view.nodes) if gap[t] > 0]
    else:
        to = min(view.nodes, key=lambda n: (-gap[n], n.encode()))
        if gap[to] <= 0:
            return []
        pairs = [(f, to, bonds[f] * min(-gap[f], gap[to]) // due[f]) for f in sources if f != to]
    acts = []
    for frm, to, amount in pairs:
        amount = amount // scenario.LPT_WEI * scenario.LPT_WEI
        if amount and gains(frm, to):
            acts.append(StakeAct(d.name, "transfer", {"from": frm, "to": to, "amount_wei": amount}))
    return acts


@dataclass(frozen=True)
class Option:
    """One key a delegator's strategy takes: its kind (int or str), its
    default (None: the entry must give it), and the values it may have: a
    whole number from least (0 or 1) to most (None: no top), a string among
    names."""
    kind: type
    default: int | str | None = None
    least: int = 0
    most: int | None = None
    among: tuple[str, ...] = ()


@dataclass(frozen=True)
class Strategy:
    """A delegator's strategy: what it decides, and the options it takes.
    The scenario reader reads a delegator entry's options from here."""
    decide: Callable
    options: dict[str, Option]


LARGEST_GAP, SPREAD = "largest_gap", "spread"
# How often it looks, and from which round: member i of its entry acts only in file rounds r with
# (r - 1) mod n = (o + i - 1) mod n, n its look_every_rounds and o its look_offset_rounds (delegate()).
LOOKING = {"look_every_rounds": Option(int, 1, least=1), "look_offset_rounds": Option(int, 0)}
# Which moves it makes and where they go (toward()).
CHOOSING = {"least_gain_millionths": Option(int, 0), "placing": Option(str, LARGEST_GAP, among=(LARGEST_GAP, SPREAD))}

STRATEGIES = {
    "hold": Strategy(hold, {}),
    "follow_fees": Strategy(follow_fees, {"fee_rounds": Option(int, least=1), **LOOKING, **CHOOSING}),
    "wander": Strategy(wander, {"chance_millionths": Option(int, least=0, most=scenario.MILLION), **LOOKING}),
    "follow_yield": Strategy(follow_yield, {"yield_rounds": Option(int, least=1), **LOOKING, **CHOOSING}),
}


def claim_due(o: scenario.Orchestrator, view: View, draw) -> list[StakeAct]:
    """Claims, as its own operator key, every earning round its node may claim
    now, oldest first, one claim each (R-12)."""
    return [StakeAct(o.name, "claim", {"node": o.name, "earned_round": n})
            for n in view.nodes[o.name].claimable_rounds]


def offer_acts(o: scenario.Orchestrator, capability: str, price: int, capacity: int) -> list[StakeAct]:
    return [StakeAct(o.name, "offer", {"capability": capability, "price_micro_usdc": price, "capacity": capacity})]


def withdraw(o: scenario.Orchestrator, capability: str) -> list[StakeAct]:
    return [StakeAct(o.name, "withdraw-offer", {"capability": capability})]


def own_rounds(view: View) -> list[dict]:
    """An operator's own record, from `me`: one entry per file round since it
    entered, oldest first, the current round's jobs last (operators act after
    the apps): its jobs served and booked by capability, its cost and switches."""
    return view.me.get("own_by_round", [])


def undercut(o: scenario.Orchestrator, view: View, draw) -> list[StakeAct]:
    """Moves each price it offers by one face of its node toward where it
    earns more, deciding from the other nodes' offers and its own jobs of the
    round: for each capability it offers, in byte order, when it served none
    of the capability's jobs this round and another node offers it at or
    below its price, it lowers its price by one face, while the price stays
    above its cost of a job; when it served some and every other node offering
    the capability asks more than its price and one face, it raises its price
    by one face. A change is a withdraw-offer and an offer, at the same
    capacity. It also claims as claim_due does."""
    acts = claim_due(o, view, draw)
    me, mine = view.nodes[o.name], own_rounds(view)
    served = mine[-1]["served"] if mine else {}
    face = o.face_micro_usdc
    for capability in by_name(me.offers):
        offer, terms = me.offers[capability], o.terms(capability)
        rivals = [v.offers[capability].price_micro_usdc for n, v in view.nodes.items()
                  if n != o.name and capability in v.offers]
        price = offer.price_micro_usdc
        least = (terms.cost_micro_usdc // face + 1) * face  # the fewest whole faces above its cost
        if not served.get(capability) and rivals and min(rivals) <= price and price - face >= least:
            new = price - face
        elif served.get(capability) and rivals and min(rivals) > price + face and price + face <= scenario.MAX_FACES * face:
            new = price + face
        else:
            continue
        acts += withdraw(o, capability) + offer_acts(o, capability, new, offer.capacity)
    return acts


def switch_capability(o: scenario.Orchestrator, view: View, draw) -> list[StakeAct]:
    """Serves another capability when it pays better. It serves one at a
    time, c, the first it offers in byte order. A capability x of its terms
    (offers and may_offer) that it does not offer now pays better in an ended round when some other node
    whose offers are x alone settled more fees in that round than this node
    did, by more than its switch_cost_micro_usdc. When one has paid better in
    each of the last patience_rounds ended rounds, and it has served c for at
    least that many of its own rounds since it entered or last switched, it
    switches: withdraw-offer c and offer x at its terms. Of several, the one
    whose best such node settled most in the last ended round, of equal fees
    the name first in byte order. It also claims as claim_due does."""
    acts = claim_due(o, view, draw)
    me, mine, k = view.nodes[o.name], own_rounds(view), o.patience_rounds
    if not me.offers or len(me.fees_by_round_micro_usdc) < k or len(mine) - 1 < k or any(x["switches"] for x in mine[-1 - k:-1]):
        return acts
    c = by_name(me.offers)[0]
    best = {}
    for x in o.offers + o.may_offer:
        if x.capability in me.offers:
            continue
        alone = [v for n, v in view.nodes.items() if n != o.name and set(v.offers) == {x.capability}]
        pays = [max((v.fees_by_round_micro_usdc[j] for v in alone), default=None) for j in range(-k, 0)]
        if all(p is not None and p > me.fees_by_round_micro_usdc[j] + o.switch_cost_micro_usdc
               for p, j in zip(pays, range(-k, 0))):
            best[x.capability] = (x, pays[-1])
    if not best:
        return acts
    to = min(best, key=lambda n: (-best[n][1], n.encode()))
    terms = best[to][0]
    return acts + withdraw(o, c) + offer_acts(o, to, terms.price_micro_usdc, terms.capacity)


def draw_stake(o: scenario.Orchestrator, view: View, draw) -> list[StakeAct]:
    """Changes its reward cut and fee share to draw stake where stake would
    earn it more (R-08, R-24). With f its fees last ended round over all
    nodes' and s its stake now over all nodes' (nothing when either total is
    0): when f > s its reward is capped by its stake, so it gives its holders
    more, lowering its fee share and its reward cut each by step_millionths,
    not below 0; when f < s more stake earns it nothing, so it keeps more,
    raising its reward cut by step_millionths, to at most 10^6. Each is set
    only when it changes. It also claims as claim_due does."""
    acts = claim_due(o, view, draw)
    me, step = view.nodes[o.name], o.step_millionths
    fees = sum(v.fees_last_round_micro_usdc for v in view.nodes.values())
    stake = sum(v.stake_wei for v in view.nodes.values())
    if not fees or not stake:
        return acts
    f, s = me.fees_last_round_micro_usdc * stake, me.stake_wei * fees
    if f > s:
        if me.fee_share_millionths:
            acts.append(StakeAct(o.name, "set-fee-share", {"node": o.name,
                                                           "kept_millionths": max(0, me.fee_share_millionths - step)}))
        if me.cut_millionths:
            acts.append(StakeAct(o.name, "set-cut", {"node": o.name, "cut_millionths": max(0, me.cut_millionths - step)}))
    elif f < s and me.cut_millionths < scenario.MILLION:
        acts.append(StakeAct(o.name, "set-cut", {"node": o.name,
                                                 "cut_millionths": min(scenario.MILLION, me.cut_millionths + step)}))
    return acts


def leave_when_unpaid(o: scenario.Orchestrator, view: View, draw) -> list[StakeAct]:
    """Leaves when the work does not pay: when in each of its last
    unpaid_rounds own rounds, the current one included, what the apps booked
    to it came to less than least_fees_micro_usdc, it withdraws every offer
    it has, in byte order. The registry has no way out, so a node that has
    left stays registered, with its stake, and offers nothing. It also claims
    as claim_due does."""
    acts = claim_due(o, view, draw)
    me, mine, k = view.nodes[o.name], own_rounds(view), o.unpaid_rounds
    if me.offers and len(mine) >= k and all(sum(x["booked_micro_usdc"].values()) < o.least_fees_micro_usdc
                                            for x in mine[-k:]):
        for capability in by_name(me.offers):
            acts += withdraw(o, capability)
    return acts


def leave_when_short(o: scenario.Orchestrator, view: View, draw) -> list[StakeAct]:
    """Leaves when its cash runs short. It reads its own node's offers and
    claimable rounds, and from `me` its own records alone: its cash at the
    round's start, its loss in its last ended round (cost less received, at
    least 0), its LPT on hand, its bond staying at each node, its parts due
    and the unbonded LPT it may withdraw now. Each round: it claims as
    claim_due does, withdraws its parts due, and withdraws its unbonded LPT
    when there is any (reason `due`); it sells every whole LPT it holds, if
    at least one, made at the market step (`holds_lpt`); and when its cash
    is below cover_rounds times its loss it withdraws every offer, in byte
    order, and unbonds its whole bond staying at its node, if above 0
    (`short`). Once it has left it never offers again; it never sets its
    reward cut or fee share, nor changes a price. It reads no rule's
    parameter and nothing of the pool."""
    me, mine = view.me, view.nodes[o.name]
    due = claim_due(o, view, draw) + parts(o, view)
    if me.get("withdrawable_wei", 0) > 0:
        due.append(StakeAct(o.name, "withdraw-unbonded", {}))
    acts = [dataclasses.replace(a, reason="due") for a in due]
    whole = me.get("lpt_wei", 0) // scenario.LPT_WEI * scenario.LPT_WEI
    if whole:
        acts.append(StakeAct(o.name, SELL, {"lpt_wei": whole}, "holds_lpt"))
    if me["cash_micro_usdc"] < o.cover_rounds * me["loss_micro_usdc"]:
        acts += [dataclasses.replace(a, reason="short") for c in by_name(mine.offers) for a in withdraw(o, c)]
        bond = me.get("bonds_wei", {}).get(o.name, 0)
        if bond:
            acts.append(StakeAct(o.name, "unbond", {"node": o.name, "amount_wei": bond}, "short"))
    return acts


def terms(o: scenario.Orchestrator, view: View, cut: int, kept: int) -> list[StakeAct]:
    """The acts that bring its reward cut and fee share as they stand to
    these, the fee share first, each only when it differs."""
    me, acts = view.nodes[o.name], []
    if me.fee_share_millionths != kept:
        acts.append(StakeAct(o.name, "set-fee-share", {"node": o.name, "kept_millionths": kept}))
    if me.cut_millionths != cut:
        acts.append(StakeAct(o.name, "set-cut", {"node": o.name, "cut_millionths": cut}))
    return acts


def set_terms(o: scenario.Orchestrator, view: View, draw) -> list[StakeAct]:
    """Holds the terms the file gives it: its reward cut at
    reward_cut_millionths and its fee share at fee_kept_millionths, each set
    when the one as it stands differs, so in its first round, counting from
    the next (R-24). It also claims as claim_due does."""
    return claim_due(o, view, draw) + terms(o, view, o.reward_cut_millionths, o.fee_kept_millionths)


def flip_terms(o: scenario.Orchestrator, view: View, draw) -> list[StakeAct]:
    """Offers its holders everything, then keeps everything, in turns of
    flip_rounds file rounds: in rounds 1 to flip_rounds its reward cut and fee
    share are 0, so its holders get all of its reward and all of its USDC
    half; in the next flip_rounds both are 10^6, so it keeps all of each; and
    so on. It sets each, in the round, when the one as it stands differs, and
    each counts from the next round (R-24). With flip_rounds at least the
    file's rounds it never keeps: the terms it first offered, held. It also
    claims as claim_due does."""
    want = 0 if (view.round - 1) // o.flip_rounds % 2 == 0 else scenario.MILLION
    return claim_due(o, view, draw) + terms(o, view, want, want)


def claim_after_clean_round(o: scenario.Orchestrator, view: View, draw) -> list[StakeAct]:
    """Claims when a claim is paid in full: only in a round whose last ended
    round sent its node at least one job and saw none fail, as every
    validator observes it (jobs_sent_by_round, jobs_failed_by_round), and
    then every round it may claim, oldest first, as claim_due does. A claim
    reads the score as the round's votes leave it (R-11, R-12), and an honest
    validator votes the last ended round's share served. A round it never
    gets to claim in its window is never minted."""
    me = view.nodes[o.name]
    if me.jobs_sent_by_round and me.jobs_sent_by_round[-1] and not me.jobs_failed_by_round[-1]:
        return claim_due(o, view, draw)
    return []


ORCHESTRATOR_STRATEGIES = {"hold": hold, "claim_due": claim_due, "undercut": undercut,
                           "switch_capability": switch_capability, "draw_stake": draw_stake,
                           "leave_when_unpaid": leave_when_unpaid, "set_terms": set_terms, "flip_terms": flip_terms,
                           "claim_after_clean_round": claim_after_clean_round, scenario.SHORT: leave_when_short}


def delegate(delegator: scenario.Delegator, view: View, draw) -> list:
    """A delegator's acts for the round, by the strategy the file names: none
    in a round it does not look in, before anything is read or drawn."""
    strategy = STRATEGIES[delegator.strategy]
    if "look_every_rounds" in strategy.options:
        every, offset = delegator.option("look_every_rounds"), delegator.option("look_offset_rounds")
        if (view.round - 1) % every != (offset + delegator.member - 1) % every:
            return []
    return strategy.decide(delegator, view, draw)


def operate(orchestrator: scenario.Orchestrator, view: View, draw) -> list:
    """An orchestrator's acts for the round, by the strategy the file names."""
    return ORCHESTRATOR_STRATEGIES[orchestrator.strategy](orchestrator, view, draw)


# --- the validator role ---------------------------------------------------------

def served(view: View, back: int) -> dict[str, int]:
    """honest's scores for the ended round `back` rounds before the last: for
    each node with at least one job sent in it, floor(served x 10^6 / sent).
    None of a node with no jobs that round, nor of a round before the run."""
    out = {}
    for name, node in view.nodes.items():
        if len(node.jobs_sent_by_round) > back:
            sent = node.jobs_sent_by_round[-1 - back]
            if sent:
                out[name] = (sent - node.jobs_failed_by_round[-1 - back]) * scenario.MILLION // sent
    return out


def honest(s: scenario.Scenario, o: scenario.Orchestrator, view: View) -> dict[str, int]:
    """What it saw of the last ended round."""
    return served(view, 0)


def absent(s: scenario.Scenario, o: scenario.Orchestrator, view: View) -> dict[str, int]:
    """Opted in and seated, it never votes."""
    return {}


def late(s: scenario.Scenario, o: scenario.Orchestrator, view: View) -> dict[str, int]:
    """What honest would have voted late_rounds rounds earlier."""
    return served(view, o.late_rounds)


def colluding(s: scenario.Scenario, o: scenario.Orchestrator, view: View) -> dict[str, int]:
    """10^6 for every node of its group (the file's colluding validators of
    the same validator_group, itself included) and 0 for every other node."""
    group = {x.name for x in s.orchestrators if x.validator == "colluding" and x.validator_group == o.validator_group}
    return {n: scenario.MILLION if n in group else 0 for n in view.nodes}


VALIDATOR_STRATEGIES = {"honest": honest, "absent": absent, "late": late, "colluding": colluding}


def validate(s: scenario.Scenario, o: scenario.Orchestrator, view: View, draw) -> list[StakeAct]:
    """A validator's votes for the round: while it is a member of the round
    (`me["member"]`), one vote for each node, in byte order of name, whose
    score by its strategy differs from its own standing vote on it
    (`me["votes"]`; none counts as 10^6, R-11). Every node is scored alike,
    its own included."""
    if not view.me.get("member"):
        return []
    standing = view.me.get("votes", {})
    wanted = VALIDATOR_STRATEGIES[o.validator](s, o, view)
    return [StakeAct(o.name, "vote", {"node": o.name, "target": n, "score": wanted[n]})
            for n in by_name(wanted) if wanted[n] != standing.get(n, scenario.MILLION)]


def opt_in_round(o: scenario.Orchestrator) -> int:
    """The file's round a validator opts in: the first in which its node's own
    bond counts, round 1 for a node there from the start, else the round
    after it entered (a bond counts from the round after it was made)."""
    return 1 if o.enter_round <= 1 else o.enter_round + 1


def opt_in_made(s: scenario.Scenario, o: scenario.Orchestrator) -> int:
    """The file's round a validator's opt-in is made in: its opt_in_round,
    or, when its node is down then, the first round after it that the node
    is up (a late opt-in). The node is back by the file's last round, since
    every fault of a node ends within the file."""
    r = opt_in_round(o)
    while s.down(o.name, r):
        r += 1
    return r


def opt_in(o: scenario.Orchestrator) -> StakeAct:
    """The validator role's act at the run's start: its node opts in (R-13)."""
    return StakeAct(o.name, "opt-in", {"node": o.name})
