"""What each participant decides: one function, decide(view, draw) -> acts,
the same code in every way of running. A route or strategy is a name the
scenario gives; ROUTES and STRATEGIES hold each one this simulator has.

Standard library only; it reads nothing but the view and the draw.
"""
from __future__ import annotations

import scenario
from world import Job, View


def lowest_price(view: View, capability: str, job: int, draw) -> tuple[str, int] | None:
    """The node offering the capability at the lowest price, and that price;
    of equal prices, the name first in byte order. None when no node offers
    it. It takes no draw."""
    offers = [(node.offers[capability].price_micro_usdc, name.encode(), name)
              for name, node in view.nodes.items() if capability in node.offers]
    if not offers:
        return None
    price, _, name = min(offers)
    return name, price


def stake_weighted(view: View, capability: str, job: int, draw) -> tuple[str, int] | None:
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


ROUTES = {"lowest_price": lowest_price, "stake_weighted": stake_weighted}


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
            to, price = route(view, capability, job, draw) or (None, 0)
            acts.append(Job(app.name, capability, to, price))
    return acts


def hold(delegator: scenario.Delegator, view: View, draw) -> list:
    """A delegator that keeps its starting bond: it does nothing."""
    return []


STRATEGIES = {"hold": hold}


def delegate(delegator: scenario.Delegator, view: View, draw) -> list:
    """A delegator's acts for the round, by the strategy the file names."""
    return STRATEGIES[delegator.strategy](delegator, view, draw)
