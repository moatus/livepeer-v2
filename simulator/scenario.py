"""The scenario reader: a scenario file, as formats/first-loop.toml shows it,
read into named participants, and the draw every run takes its chance from.

Standard library only. It reads no chain, demo or running process, so every
way of running a scenario reads it the same way. A file that cannot be run is
refused before anything starts with a ScenarioError carrying one of the codes
below and the name of the entry at fault.
"""
from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from pathlib import Path

SCENARIO_UNREADABLE = "SCENARIO_UNREADABLE"
UNKNOWN_FIELD = "UNKNOWN_FIELD"
DUPLICATE_NAME = "DUPLICATE_NAME"
UNKNOWN_NAME = "UNKNOWN_NAME"
PRICE_NOT_ON_FACE = "PRICE_NOT_ON_FACE"

LPT_WEI = 10**18
MILLION = 10**6
MAX_FACES = 100  # a price is 1 to 100 whole faces of its node
ROUTES = ("lowest_price", "stake_weighted")
STRATEGIES = ("hold",)


class ScenarioError(Exception):
    def __init__(self, code: str, name: str, detail: str):
        super().__init__(f"{code}: {name}: {detail}")
        self.code, self.name, self.detail = code, name, detail


@dataclass(frozen=True)
class Offer:
    capability: str
    price_micro_usdc: int  # what a job settles, P
    capacity: int  # the runner's jobs at once
    cost_micro_usdc: int  # an assumption, not a measurement
    faces: int  # k: P is k whole faces of the node

    @property
    def advertised_micro_usdc(self) -> int:
        """The node advertises P - 1, so a job sends exactly k tickets."""
        return self.price_micro_usdc - 1


@dataclass(frozen=True)
class Orchestrator:
    name: str
    self_stake_lpt: int
    face_micro_usdc: int
    offers: tuple[Offer, ...]


@dataclass(frozen=True)
class App:
    name: str
    budget_micro_usdc: int
    route: str
    demand: dict[str, int]  # base jobs a round, by capability
    vary_millionths: int
    demand_from: tuple[tuple[int, dict[str, int]], ...] = ()  # (round, base from that round on), rounds ascending

    def demand_at(self, round_: int) -> dict[str, int]:
        """The base demand in force in the file's round: `demand`, or the
        last step of `demand_from` whose round is at or before it."""
        base = self.demand
        for start, step in self.demand_from:
            if start <= round_:
                base = step
        return base


@dataclass(frozen=True)
class Delegator:
    name: str
    lpt: int
    strategy: str
    start_on: str


@dataclass(frozen=True)
class Scenario:
    name: str
    seed: int
    rounds: int
    capabilities: dict[str, str]  # capability: its runner
    orchestrators: tuple[Orchestrator, ...]
    apps: tuple[App, ...]
    delegators: tuple[Delegator, ...]

    def draw(self, name: str, round_: int, purpose: str) -> int:
        return draw(self.seed, name, round_, purpose)

    def jobs(self, app: App, capability: str, round_: int) -> int:
        """The jobs an app sends for a capability in the file's round."""
        return jobs(app, capability, round_, lambda purpose: self.draw(app.name, round_, purpose))


def jobs(app: App, capability: str, round_: int, draw) -> int:
    """The jobs an app sends for a capability in the file's round, from the
    base demand in force then, `draw(purpose)` being its draw for the round."""
    base = app.demand_at(round_).get(capability, 0)
    vary = base * app.vary_millionths // MILLION
    if vary == 0:
        return base
    return base - vary + draw(f"demand/{capability}") % (2 * vary + 1)


def draw(seed: int, name: str, round_: int, purpose: str) -> int:
    """The first 8 bytes, big-endian, of SHA-256 of <seed>/<name>/<round>/<purpose>."""
    text = f"{seed}/{name}/{round_}/{purpose}"
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


# --- reading ----------------------------------------------------------------

TOP = {"name": str, "seed": int, "rounds": int, "capabilities": dict,
       "orchestrators": list, "apps": list, "delegators": list}
TOP_REQUIRED = ("name", "seed", "rounds", "capabilities")
CAPABILITY = {"runner": str}
ORCHESTRATOR = {"name": str, "self_stake_lpt": int, "offers": list, "ticket_face_micro_usdc": int}
OFFER = {"capability": str, "price_micro_usdc": int, "capacity": int, "cost_micro_usdc": int}
APP = {"name": str, "budget_micro_usdc": int, "route": str, "demand": dict, "vary_millionths": int,
       "demand_from": list}
STEP = {"round": int, "demand": dict}
DELEGATOR = {"name": str, "count": int, "lpt": int, "strategy": str, "start_on": str}
OPTIONAL = {"ticket_face_micro_usdc", "vary_millionths", "count", "demand_from"}
# Whole numbers that must be at least one; every other whole number is at least zero.
POSITIVE = {"rounds", "capacity", "ticket_face_micro_usdc", "count"}


def read(path: str | Path) -> Scenario:
    try:
        text = Path(path).read_text()
    except (OSError, UnicodeDecodeError) as error:
        raise ScenarioError(SCENARIO_UNREADABLE, str(path), str(error)) from None
    return parse(text)


def parse(text: str) -> Scenario:
    try:
        top = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError) as error:  # ValueError: a number past Python's digit limit
        raise ScenarioError(SCENARIO_UNREADABLE, "the file", str(error)) from None
    entry(top, TOP, "the file", required=TOP_REQUIRED)
    names: set[str] = set()

    def claim(name: str) -> str:
        valid(name)
        if name in names:
            raise ScenarioError(DUPLICATE_NAME, name, "two participants have this name")
        names.add(name)
        return name

    capabilities = {}
    for capability, spec in top["capabilities"].items():
        if not isinstance(spec, dict):
            raise ScenarioError(SCENARIO_UNREADABLE, capability, "a capability is a table with its runner")
        entry(spec, CAPABILITY, capability)
        capabilities[capability] = spec["runner"]

    orchestrators = []
    for raw in table_list(top, "orchestrators"):
        entry(raw, ORCHESTRATOR, raw.get("name"), required=("name", "self_stake_lpt", "offers"))
        name = claim(raw["name"])
        offers = []
        for item in raw["offers"]:
            if not isinstance(item, dict):
                raise ScenarioError(SCENARIO_UNREADABLE, name, "an offer is a table")
            entry(item, OFFER, name)
            known(item["capability"], capabilities, name, "capability")
            if any(o["capability"] == item["capability"] for o in offers):
                raise ScenarioError(DUPLICATE_NAME, name, f"two offers for {item['capability']}")
            offers.append(item)
        if not offers:
            raise ScenarioError(SCENARIO_UNREADABLE, name, "a node offers at least one capability")
        face = raw.get("ticket_face_micro_usdc", min(o["price_micro_usdc"] for o in offers))
        checked = []
        for o in offers:
            faces, rest = divmod(o["price_micro_usdc"], face) if face else (0, 0)
            if rest or not 1 <= faces <= MAX_FACES:
                raise ScenarioError(PRICE_NOT_ON_FACE, name, f"{o['capability']} at {o['price_micro_usdc']} is not"
                                    f" 1 to {MAX_FACES} whole faces of {face}")
            checked.append(Offer(o["capability"], o["price_micro_usdc"], o["capacity"], o["cost_micro_usdc"], faces))
        orchestrators.append(Orchestrator(name, raw["self_stake_lpt"], face, tuple(checked)))

    apps = []
    for raw in table_list(top, "apps"):
        entry(raw, APP, raw.get("name"), required=("name", "budget_micro_usdc", "route", "demand"))
        name = claim(raw["name"])
        known(raw["route"], ROUTES, name, "route")
        demand(raw["demand"], capabilities, name, "demand")
        vary = raw.get("vary_millionths", 0)
        if vary > MILLION:
            raise ScenarioError(SCENARIO_UNREADABLE, name, "vary_millionths is at most 1000000")
        steps = []
        for step in raw.get("demand_from", []):
            if not isinstance(step, dict):
                raise ScenarioError(SCENARIO_UNREADABLE, name, "each of demand_from is a table")
            entry(step, STEP, name)
            if not (steps[-1][0] if steps else 0) < step["round"] <= top["rounds"]:
                raise ScenarioError(SCENARIO_UNREADABLE, name, f"demand_from's rounds ascend, each once, from 1 to"
                                    f" {top['rounds']}; round {step['round']} does not")
            demand(step["demand"], capabilities, name, f"demand_from round {step['round']}")
            steps.append((step["round"], dict(step["demand"])))
        apps.append(App(name, raw["budget_micro_usdc"], raw["route"], dict(raw["demand"]), vary, tuple(steps)))

    nodes = [o.name for o in orchestrators]
    delegators = []
    for raw in table_list(top, "delegators"):
        entry(raw, DELEGATOR, raw.get("name"), required=("name", "lpt", "strategy", "start_on"))
        known(raw["strategy"], STRATEGIES, raw["name"], "strategy")
        known(raw["start_on"], nodes, raw["name"], "node")
        count = raw.get("count")
        valid(raw["name"])
        if count is None:
            expanded = [raw["name"]]
        else:
            width = max(2, len(str(count)))
            expanded = [f"{raw['name']}-{i:0{width}d}" for i in range(1, count + 1)]
        for name in expanded:
            delegators.append(Delegator(claim(name), raw["lpt"], raw["strategy"], raw["start_on"]))

    return Scenario(top["name"], top["seed"], top["rounds"], capabilities,
                    tuple(orchestrators), tuple(apps), tuple(delegators))


def demand(table: dict, capabilities: dict, name: str, what: str) -> None:
    """A demand table: base jobs a round, each of a capability the file has."""
    for capability, base in table.items():
        known(capability, capabilities, name, "capability")
        whole(base, name, f"{what}.{capability}", positive=False)


def valid(name: str) -> None:
    if not name or "/" in name:
        raise ScenarioError(SCENARIO_UNREADABLE, name or "an entry", "a name is not empty and holds no /")


def table_list(top: dict, key: str) -> list[dict]:
    items = top.get(key, [])
    for item in items:
        if not isinstance(item, dict):
            raise ScenarioError(SCENARIO_UNREADABLE, key, f"each of {key} is a table")
    return items


def entry(raw: dict, keys: dict, name, required=None) -> None:
    """Refuse an unknown key, a missing one, and a value of the wrong kind."""
    name = name if isinstance(name, str) else "an entry"
    for key in raw:
        if key not in keys:
            raise ScenarioError(UNKNOWN_FIELD, name, f"{key} is not a key of this entry")
    for key in required if required is not None else [k for k in keys if k not in OPTIONAL]:
        if key not in raw:
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"{key} is missing")
    for key, value in raw.items():
        if keys[key] is int:
            whole(value, name, key, positive=key in POSITIVE)
        elif not isinstance(value, keys[key]):
            raise ScenarioError(SCENARIO_UNREADABLE, name, f"{key} is not a {keys[key].__name__}")


def whole(value, name: str, key: str, positive: bool) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < (1 if positive else 0):
        least = "one" if positive else "zero"
        raise ScenarioError(SCENARIO_UNREADABLE, name, f"{key} is a whole number of at least {least}")


def known(value: str, among, name: str, what: str) -> None:
    if value not in among:
        raise ScenarioError(UNKNOWN_NAME, name, f"no {what} is named {value}")
