"""The run record: the folder a run leaves, its readers, and the
reconciliation that gives its outcome (formats/README.md).

The record writes what the world read and what the acts were; the figures
a rule defines are figures.py's. Reconciliation is a function over what was
recorded, so a kept run folder can be reconciled again in seconds. This
module reads no chain, demo or running process.
"""
from __future__ import annotations

import json
from pathlib import Path

import figures
import scenario
from world import RoundRead

RECONCILED = "RECONCILED"
SETTLED_OVER_BOOKED = "SETTLED_OVER_BOOKED"
BOOKED_UNSETTLED = "BOOKED_UNSETTLED"
CALCULATOR_DIFFERS = "CALCULATOR_DIFFERS"
INCOMPLETE = "INCOMPLETE"
DRAIN_ROUNDS = 2  # a ticket is valid in its creation round and the two after (R-22)

JOB = ("round", "who", "act", "capability", "to", "outcome", "booked_micro_usdc")
REFUSED_JOB = ("round", "who", "act", "capability", "to", "outcome", "code", "booked_micro_usdc")
ROUND = ("round", "chain_round", "fees_micro_usdc", "stake_wei", "capped_wei", "orchestrators", "apps",
         "carried_micro_usdc")
NODE = ("fees", "kept", "stake_wei", "eligible_wei", "cost")
APP = ("booked", "settled", "unserved")
RUN = ("name", "way", "seed", "rounds", "first_chain_round", "started_utc", "pins", "rulebook", "deployment",
       "orchestrators", "strategies", "stand_ins", "changed_parameters", "accounts", "explorer", "outcome")
EXPLORER = ("block", "chain_block", "names", "rounds")
EXPLORER_ROUND = ("fees_micro_usdc", "stake_wei", "eligible_wei", "capped_wei")
OUTCOME = ("code", "round", "detail")


class RecordError(Exception):
    """A record that is not in the frozen format."""


def keys(what: str, got: dict, want: tuple) -> None:
    if not isinstance(got, dict) or tuple(got) != want:
        raise RecordError(f"{what}: keys {list(got) if isinstance(got, dict) else got!r}, expected {list(want)}")


# --- lines ----------------------------------------------------------------------

def job_line(round_: int, act, outcome: str, code: str | None, booked: int) -> dict:
    line = {"round": round_, "who": act.who, "act": "job", "capability": act.capability, "to": act.to,
            "outcome": outcome}
    if outcome != "succeeded":
        line["code"] = code
    line["booked_micro_usdc"] = booked
    return line


def round_line(s: scenario.Scenario, round_: int, read: RoundRead, acts: list[dict], carried: int) -> dict:
    """A round's line of rounds.jsonl: what was read of its chain round, the
    calculator's figures for those fees and stakes, and the round's acts."""
    calc = figures.round_figures(read.chain_round, read.fees_micro_usdc, read.stake_wei)
    mine = [a for a in acts if a["round"] == round_]
    orchestrators = {}
    for o in s.orchestrators:
        served = [a for a in mine if a["to"] == o.name and a["outcome"] == "succeeded"]
        costs = {x.capability: x.cost_micro_usdc for x in o.offers}
        orchestrators[o.name] = {"fees": read.fees_micro_usdc.get(o.name, 0), "kept": calc["nodes"][o.name]["kept"],
                                 "stake_wei": str(read.stake_wei[o.name]),
                                 "eligible_wei": calc["nodes"][o.name]["eligible_wei"],
                                 "cost": sum(costs[a["capability"]] for a in served)}
    apps = {}
    for app in s.apps:
        booked = {}
        for a in mine:
            if a["who"] == app.name:
                booked[a["capability"]] = booked.get(a["capability"], 0) + a["booked_micro_usdc"]
        settled = {n: v for n, v in read.settled_micro_usdc.get(app.name, {}).items() if v}
        apps[app.name] = {"booked": booked, "settled": settled,
                          "unserved": sum(1 for a in mine if a["who"] == app.name and a["outcome"] != "succeeded")}
    return {"round": round_, "chain_round": read.chain_round,
            "fees_micro_usdc": sum(o["fees"] for o in orchestrators.values()),
            "stake_wei": str(sum(read.stake_wei.values())), "capped_wei": calc["capped_wei"],
            "orchestrators": orchestrators, "apps": apps, "carried_micro_usdc": carried}


def check_act(line: dict) -> None:
    keys("a job line", line, REFUSED_JOB if line.get("outcome") != "succeeded" else JOB)
    if line["outcome"] not in ("succeeded", "refused") or line["act"] != "job":
        raise RecordError(f"a job line's act or outcome: {line['act']!r}, {line['outcome']!r}")


def check_round(line: dict) -> None:
    keys("a round line", line, ROUND)
    for name, node in line["orchestrators"].items():
        keys(f"round {line['round']} node {name}", node, NODE)
    for name, app in line["apps"].items():
        keys(f"round {line['round']} app {name}", app, APP)


def check_run(run: dict) -> None:
    keys("run.json", run, RUN)
    keys("run.json explorer", run["explorer"], EXPLORER)
    for r, figs in run["explorer"]["rounds"].items():
        keys(f"run.json explorer round {r}", figs, EXPLORER_ROUND)
    keys("run.json outcome", run["outcome"], OUTCOME)


def read_lines(path: Path) -> list[dict]:
    try:
        return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    except (OSError, ValueError) as error:
        raise RecordError(f"{path}: {error}") from None


def read(folder: Path) -> tuple[scenario.Scenario, dict, list[dict], list[dict]]:
    """A run folder: its scenario, run.json, acts and round lines, each checked against the format."""
    folder = Path(folder)
    s = scenario.read(folder / "scenario.toml")
    try:
        run = json.loads((folder / "run.json").read_text())
    except (OSError, ValueError) as error:
        raise RecordError(f"{folder / 'run.json'}: {error}") from None
    check_run(run)
    acts, rounds = read_lines(folder / "acts.jsonl"), read_lines(folder / "rounds.jsonl")
    for line in acts:
        check_act(line)
    for line in rounds:
        check_round(line)
    check_rollups(s, acts, rounds)
    return s, run, acts, rounds


CALCULATED = ("capped_wei", "kept", "eligible_wei")  # the calculator's: reconciliation compares them (CALCULATOR_DIFFERS)


def check_rollups(s: scenario.Scenario, acts: list[dict], rounds: list[dict], booked: int = 0, settled: int = 0) -> None:
    """Each round line's own sums against what they are summed from: the
    totals, costs, bookings, unserved counts and carried are recomputed from
    the line's node fees and stakes, its settlements and the acts, and a line
    whose stored figure differs is refused. Carried is recomputed here, apart
    from the writer's own running sum. `booked` and `settled` are the totals
    of the rounds before the first line given, whose acts are not given."""
    by_round = by_round_of(acts)
    counted = None  # the last round whose acts are counted in `booked`
    for line in rounds:
        r = line["round"]
        settled += sum(v for app in line["apps"].values() for v in app["settled"].values())
        upto = [rr for rr in by_round if rr <= r] if counted is None else range(counted + 1, r + 1)
        booked += sum(a["booked_micro_usdc"] for rr in upto for a in by_round.get(rr, ()))
        counted = r if counted is None else max(counted, r)
        nodes = line["orchestrators"]
        read = RoundRead(line["chain_round"], {n: o["fees"] for n, o in nodes.items()},
                         {o.name: int(nodes.get(o.name, {}).get("stake_wei", 0)) for o in s.orchestrators},
                         {a: dict(app["settled"]) for a, app in line["apps"].items()})
        want = round_line(s, r, read, by_round.get(r, []), booked - settled)
        want["capped_wei"] = line["capped_wei"]
        for n, o in want["orchestrators"].items():
            for figure in CALCULATED[1:]:
                o[figure] = nodes.get(n, {}).get(figure)
        if line != want:
            raise RecordError(f"round {r}: " + "; ".join(differences(line, want)))


def by_round_of(acts: list[dict]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for a in acts:
        out.setdefault(a["round"], []).append(a)
    return out


def differences(got, want, at: str = "") -> list[str]:
    if isinstance(got, dict) and isinstance(want, dict):
        return [d for k in [*want, *(k for k in got if k not in want)]
                for d in differences(got.get(k), want.get(k), f"{at}.{k}" if at else k)]
    return [] if got == want else [f"{at} is {got!r}, its own lines give {want!r}"]


# --- the folder -------------------------------------------------------------------

class Record:
    """A run folder being written: the scenario as run, then each act and
    each round as it happens, and run.json, rewritten at each change."""

    def __init__(self, folder: Path, s: scenario.Scenario, text: str, run: dict):
        self.folder, self.s, self.run = Path(folder), s, run
        self.folder.mkdir(parents=True)
        (self.folder / "scenario.toml").write_text(text)
        (self.folder / "acts.jsonl").write_text("")
        (self.folder / "rounds.jsonl").write_text("")
        self.acts: list[dict] = []
        self.rounds: list[dict] = []
        self.by_round: dict[int, list[dict]] = {}
        self.booked = self.settled = 0  # to the last round line written
        self.write_run()

    def write_run(self) -> None:
        check_run(self.run)
        (self.folder / "run.json").write_text(json.dumps(self.run, indent=1) + "\n")

    def act(self, line: dict) -> None:
        check_act(line)
        self.acts.append(line)
        self.by_round.setdefault(line["round"], []).append(line)
        with open(self.folder / "acts.jsonl", "a") as f:
            f.write(json.dumps(line, separators=(",", ":")) + "\n")

    def jobs(self, round_: int) -> int:
        return len(self.by_round.get(round_, ()))

    def round(self, round_: int, read: RoundRead) -> dict:
        """The round's line, written once its own sums are checked; each round
        costs the same however many came before."""
        last = self.rounds[-1]["round"] if self.rounds else 0
        mine = [a for r in range(last + 1, round_ + 1) for a in self.by_round.get(r, ())]
        booked = self.booked + sum(a["booked_micro_usdc"] for a in mine)
        settled = self.settled + sum(sum(v.values()) for v in read.settled_micro_usdc.values())
        line = round_line(self.s, round_, read, self.by_round.get(round_, []), booked - settled)
        check_round(line)
        check_rollups(self.s, mine, [line], self.booked, self.settled)
        self.booked, self.settled = booked, settled
        self.rounds.append(line)
        if read.explorer is not None:
            self.run["explorer"]["rounds"][str(read.chain_round)] = read.explorer
        with open(self.folder / "rounds.jsonl", "a") as f:
            f.write(json.dumps(line, separators=(",", ":")) + "\n")
        self.write_run()
        return line

    def unsettled(self) -> dict[tuple[str, str], int]:
        """Each app and node whose booked to date differs from its settled to date."""
        return {k: v for k, v in balance(self.acts, self.rounds).items() if v}


def balance(acts: list[dict], rounds: list[dict]) -> dict[tuple[str, str], int]:
    """Booked less settled to date, by app and node."""
    out: dict[tuple[str, str], int] = {}
    for a in acts:
        if a["to"] is not None and a["booked_micro_usdc"]:
            out[(a["who"], a["to"])] = out.get((a["who"], a["to"]), 0) + a["booked_micro_usdc"]
    for line in rounds:
        for app, entry in line["apps"].items():
            for node, v in entry["settled"].items():
                out[(app, node)] = out.get((app, node), 0) - v
    return out


# --- reconciliation ---------------------------------------------------------------

def outcome(code: str, round_: int | None = None, detail: str = "") -> dict:
    return {"code": code, "round": round_, "detail": detail}


def reconcile(s: scenario.Scenario, run: dict, acts: list[dict], rounds: list[dict]) -> dict:
    """The record's outcome: RECONCILED, or the first of the four failures
    found, in round order (formats/README.md)."""
    live = run["way"] == "live"
    by_round = by_round_of(acts)
    left: dict[tuple[str, str], int] = {}
    for i, line in enumerate(rounds):
        r = i + 1
        if line["round"] != r:
            return outcome(INCOMPLETE, r, f"the record has no line for round {r}")
        # booked less settled to date, by app and node: the acts to this round, the lines to this one
        mine = by_round.get(r, []) + ([x for rr, xs in by_round.items() if rr < 1 for x in xs] if r == 1 else [])
        for key, v in balance(mine, [line]).items():
            left[key] = left.get(key, 0) + v
        for (app, node), v in left.items():
            if v < 0:
                return outcome(SETTLED_OVER_BOOKED, r, f"{app} settled {-v} micro-USDC more on {node} than it booked")
        fees = {n: o["fees"] for n, o in line["orchestrators"].items()}
        stake = {n: int(o["stake_wei"]) for n, o in line["orchestrators"].items()}
        calc = figures.round_figures(line["chain_round"], fees, stake)
        for n, o in line["orchestrators"].items():
            for figure in ("kept", "eligible_wei"):
                if o[figure] != calc["nodes"][n][figure]:
                    return outcome(CALCULATOR_DIFFERS, r, f"{n}'s {figure} is {o[figure]}, the calculator's"
                                                          f" {calc['nodes'][n][figure]}")
        if line["capped_wei"] != calc["capped_wei"]:
            return outcome(CALCULATOR_DIFFERS, r, f"capped_wei is {line['capped_wei']}, the calculator's {calc['capped_wei']}")
        if not live:
            continue
        shown = run["explorer"]["rounds"].get(str(line["chain_round"]))
        if shown is None:
            return outcome(INCOMPLETE, r, f"the explorer showed nothing for chain round {line['chain_round']}")
        for n, o in line["orchestrators"].items():
            for figure, field in (("fees", "fees_micro_usdc"), ("stake_wei", "stake_wei"), ("eligible_wei", "eligible_wei")):
                if shown[field].get(n) != o[figure]:
                    return outcome(CALCULATOR_DIFFERS, r, f"the explorer's {field} for {n} in chain round"
                                                          f" {line['chain_round']} is {shown[field].get(n)}, the record's {o[figure]}")
        if shown["capped_wei"] != line["capped_wei"]:
            return outcome(CALCULATOR_DIFFERS, r, f"the explorer's capped_wei for chain round {line['chain_round']} is"
                                                  f" {shown['capped_wei']}, the record's {line['capped_wei']}")
    if len(rounds) < s.rounds:
        return outcome(INCOMPLETE, len(rounds) + 1, f"the run stopped before round {len(rounds) + 1}")
    left = {k: v for k, v in balance(acts, rounds).items() if v}
    if left:
        if len(rounds) < s.rounds + DRAIN_ROUNDS:
            return outcome(INCOMPLETE, len(rounds) + 1, "the run stopped in the drain, with booked not yet settled")
        return outcome(BOOKED_UNSETTLED, len(rounds), "; ".join(f"{app} booked {v} micro-USDC more on {node} than"
                                                                f" settled" for (app, node), v in sorted(left.items())))
    # The explorer lists nodes, payers, and each node's holders on its page.
    listed = [o.name for o in s.orchestrators] + [a.name for a in s.apps] + [d.name for d in s.delegators]
    unnamed = [n for n in listed if run["explorer"]["names"].get(n) != n] if live else []
    if unnamed:
        return outcome(INCOMPLETE, len(rounds), f"the explorer does not name {', '.join(unnamed)}")
    if live and run["explorer"]["block"] < run["explorer"]["chain_block"]:
        return outcome(INCOMPLETE, len(rounds), f"the explorer's index reached block {run['explorer']['block']},"
                                                f" the chain {run['explorer']['chain_block']}")
    return outcome(RECONCILED)
