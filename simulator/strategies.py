"""What each participant decides: one function, decide(view, draw) -> acts,
the same code in every way of running. A route or strategy is a name the
scenario gives; ROUTES and STRATEGIES hold each one this simulator has.

Standard library only; it reads nothing but the view and the draw.
"""
from __future__ import annotations

import scenario
from world import Job, StakeAct, View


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
    app's draw for the round."""
    route = ROUTES[app.route]
    acts = []
    for capability in app.demand_at(view.round):
        for job in range(1, scenario.jobs(app, capability, view.round, draw) + 1):
            to, price = route(view, capability, job, draw, app) or (None, 0)
            acts.append(Job(app.name, capability, to, price))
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
    counts the moves in flight, so a move is not made twice."""
    acts = parts(d, view)
    fees = {n: sum(v.fees_by_round_micro_usdc[-d.fee_rounds:]) for n, v in view.nodes.items()}
    due = {n: v.stake_due_wei for n, v in view.nodes.items()}
    total_fees, total_stake = sum(fees.values()), sum(due.values())
    if not total_fees or not total_stake:
        return acts
    gap = {n: fees[n] * total_stake // total_fees - due[n] for n in view.nodes}
    to = min(view.nodes, key=lambda n: (-gap[n], n.encode()))
    if gap[to] <= 0:
        return acts
    bonds = view.me.get("bonds_wei", {})
    for frm in by_name(bonds):
        if frm == to or gap.get(frm, 0) >= 0 or not bonds[frm]:
            continue
        amount = bonds[frm] * min(-gap[frm], gap[to]) // due[frm] // scenario.LPT_WEI * scenario.LPT_WEI
        if amount:
            acts.append(StakeAct(d.name, "transfer", {"from": frm, "to": to, "amount_wei": amount}))
    return acts


def wander(d: scenario.Delegator, view: View, draw) -> list[StakeAct]:
    """Moves at random: when draw("wander") mod 10^6 is below its
    chance_millionths, it transfers its whole bond staying at the node where
    it has most (of equal bonds the name first in byte order) to another
    node: of the others in byte order, the one at draw("wander/to") mod
    their number."""
    acts = parts(d, view)
    if draw("wander") % scenario.MILLION >= d.chance_millionths:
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


STRATEGIES = {"hold": hold, "follow_fees": follow_fees, "wander": wander}


def claim_due(o: scenario.Orchestrator, view: View, draw) -> list[StakeAct]:
    """Claims, as its own operator key, every earning round its node may claim
    now, oldest first, one claim each (R-12)."""
    return [StakeAct(o.name, "claim", {"node": o.name, "earned_round": n})
            for n in view.nodes[o.name].claimable_rounds]


ORCHESTRATOR_STRATEGIES = {"hold": hold, "claim_due": claim_due}


def delegate(delegator: scenario.Delegator, view: View, draw) -> list:
    """A delegator's acts for the round, by the strategy the file names."""
    return STRATEGIES[delegator.strategy](delegator, view, draw)


def operate(orchestrator: scenario.Orchestrator, view: View, draw) -> list:
    """An orchestrator's acts for the round, by the strategy the file names."""
    return ORCHESTRATOR_STRATEGIES[orchestrator.strategy](orchestrator, view, draw)
