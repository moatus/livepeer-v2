"""What each participant decides: one function, decide(view, draw) -> acts,
the same code in every way of running. A route or strategy is a name the
scenario gives; ROUTES and STRATEGIES hold each one this simulator has.

Standard library only; it reads nothing but the view and the draw.
"""
from __future__ import annotations

import scenario
from world import Job, View


def lowest_price(view: View, capability: str) -> tuple[str, int] | None:
    """The node offering the capability at the lowest price, and that price;
    of equal prices, the name first in byte order. None when no node offers it."""
    offers = [(node.offers[capability].price_micro_usdc, name.encode(), name)
              for name, node in view.nodes.items() if capability in node.offers]
    if not offers:
        return None
    price, _, name = min(offers)
    return name, price


ROUTES = {"lowest_price": lowest_price}


def decide(app: scenario.App, view: View, draw) -> list[Job]:
    """An app's jobs for the round: for each capability of its demand, in
    the file's order, the jobs its demand and draw give, each to the node
    its route names. `draw(purpose)` is the app's draw for the round."""
    route = ROUTES[app.route]
    acts = []
    for capability in app.demand:
        chosen = route(view, capability)
        to, price = chosen if chosen else (None, 0)
        acts += [Job(app.name, capability, to, price)] * scenario.jobs(app, capability, draw)
    return acts


def hold(delegator: scenario.Delegator, view: View, draw) -> list:
    """A delegator that keeps its starting bond: it does nothing."""
    return []


STRATEGIES = {"hold": hold}


def delegate(delegator: scenario.Delegator, view: View, draw) -> list:
    """A delegator's acts for the round, by the strategy the file names."""
    return STRATEGIES[delegator.strategy](delegator, view, draw)
