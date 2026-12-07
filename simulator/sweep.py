"""Many fast runs into one folder, resumably and in parallel, and the table
and chart of their measures (simulator/sweep is the command over these).

`run_all` takes a list of runs, each a scenario (its text or its file), the
values to set in it and a seed, and makes each run the fast way, as
`run --fast` makes it (the same function, given a folder), in a process
pool. Each run's text is the scenario's with each value set by
scenario_text.rewrite, which changes nothing else in the text, and is read
by the scenario reader before it runs: a text the reader refuses is that
run's refusal, and nothing runs for it.

A run's folder is <into>/runs/seed-<seed>-<the first 12 hex digits of the
SHA-256 of its text>, so the same run is the same folder whenever it is
asked for. It is written as .<name>.part beside it and renamed only once its
run.json holds an outcome other than INCOMPLETE: a run is finished when its
folder has its own name and such an outcome, and is never run again. A run
that ends INCOMPLETE (stopped, or unable to go on) stays a .part folder and
is that run's refusal; a .part folder is removed and its run made again from
the start when the sweep runs again. Two sweeps into one folder at once are
not supported.
"""
from __future__ import annotations

import contextlib
import csv
import dataclasses
import functools
import hashlib
import html
import io
import json
import multiprocessing
import os
import shutil
import signal
import tomllib
from fractions import Fraction
from pathlib import Path

import measures
import record
import scenario
import scenario_text

HERE = Path(__file__).resolve().parent
RUNS = "runs"
PART = ".part"
TABLE, PAGE, CHART = "table.csv", "table.html", "chart.html"


@dataclasses.dataclass
class Made:
    """One run asked for: its text as run, its folder, whether it ran now,
    and a refusal, a sentence, when it could not be made."""
    seed: int | None
    text: str | None = None
    folder: Path | None = None
    ran: bool = False
    refused: str | None = None


class CouldNotRun(Exception):
    """A run that failed for a reason of the machine, not of its scenario."""


def path_of(key: str, text: str) -> list:
    """A key path into the scenario: a JSON list as simulator/edit takes it,
    or the dotted shorthand, in which a list's entry is named by its name,
    capability or round (orchestrators.atlas.self_stake_lpt). Unplaced when
    the file holds no value there."""
    doc = tomllib.loads(text)
    if key.startswith("["):
        try:
            path = json.loads(key)
        except json.JSONDecodeError as error:
            raise scenario_text.Unplaced(f"{key} is not a JSON list: {error}") from None
        if not isinstance(path, list) or not path:
            raise scenario_text.Unplaced(f"{key} is not a path")
    else:
        path, value = [], doc
        for step in key.split("."):
            if isinstance(value, list):
                named = [{k: v} for k in scenario_text.IDENTIFIED_BY
                         for v in ((step, int(step)) if step.isdigit() else (step,))
                         if sum(isinstance(i, dict) and i.get(k) == v for i in value) == 1]
                if not named:
                    raise scenario_text.Unplaced(f"{key}: no one entry is named {step}")
                (k, v), = named[0].items()
                path.append({k: v})
                value = next(i for i in value if isinstance(i, dict) and i.get(k) == v)
            elif isinstance(value, dict) and step in value:
                path.append(step)
                value = value[step]
            else:
                raise scenario_text.Unplaced(f"{key} is not in the file")
    scenario_text.at(doc, path)
    return path


def folder_name(s: scenario.Scenario, text: str) -> str:
    return f"seed-{s.seed}-{hashlib.sha256(text.encode()).hexdigest()[:12]}"


@functools.cache
def run_command():
    """simulator/run as a module, whose fast() each run calls."""
    import importlib.machinery
    import importlib.util

    loader = importlib.machinery.SourceFileLoader("run_command", str(HERE / "run"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def quiet() -> None:
    """A worker leaves Ctrl-C to the sweep, which stops the pool."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)


def ended(folder: Path) -> dict | None:
    """The outcome in a run's run.json, or None while it is INCOMPLETE: as a
    run is from its start, and stays when it is stopped or cannot go on."""
    outcome = json.loads((folder / "run.json").read_text())["outcome"]
    return None if outcome["code"] == record.INCOMPLETE else outcome


def finished(folder: Path) -> bool:
    try:
        return ended(folder) is not None
    except (OSError, ValueError, KeyError, TypeError):
        return False


def one(job: tuple[str, str, bool]) -> tuple[str, str | None, str | None]:
    """Make one run into its .part folder and, once it has ended, rename it to
    its own name: (its name, why it was not made or None, an error or None).
    A run that ends INCOMPLETE is left as a .part folder, made again next time."""
    text, final, reports = job
    final = Path(final)
    part = final.with_name(f".{final.name}{PART}")
    try:
        shutil.rmtree(part, ignore_errors=True)
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            run_command().fast(None, scenario.parse(text), folder=part, text=text, report=reports)
        if not part.is_dir():  # the fast world refused the file before it began
            lines = said.getvalue().strip().splitlines()
            return final.name, lines[-1] if lines else "refused", None
        if ended(part) is None:
            detail = json.loads((part / "run.json").read_text())["outcome"]["detail"]
            return final.name, f"{record.INCOMPLETE}: {detail}", None
        shutil.rmtree(final, ignore_errors=True)  # a folder of the name that holds no ended run
        os.rename(part, final)
    except Exception as error:  # noqa: BLE001 - the sweep says it and ends "could not run"
        return final.name, None, f"{type(error).__name__}: {error}"
    return final.name, None, None


def run_all(runs: list[tuple[str | Path, list[tuple[list, str]], int | None]], into: Path,
            workers: int | None = None, said=print, reports: bool = False) -> list[Made]:
    """Each (scenario text or file, [(path, value as typed)], seed or None
    for the file's own) run the fast way into <into>/runs/, those finished
    before skipped, in parallel on up to `workers` processes (the machine's
    cores by default). Each run folder is as `run --fast` leaves it, but for
    report.html, drawn only with `reports`: on a large cast drawing it takes
    longer than the run. One Made per run asked for, in the order asked.
    Ctrl-C stops every run under way and raises KeyboardInterrupt; a run
    that fails for a reason of the machine raises CouldNotRun."""
    where = Path(into) / RUNS
    where.mkdir(parents=True, exist_ok=True)
    for stale in where.glob(f".*{PART}"):  # a stop's half-written runs: made again from the start
        shutil.rmtree(stale, ignore_errors=True)
    made, todo = [], {}
    for source, overrides, seed in runs:
        m = Made(seed)
        made.append(m)
        text = Path(source).read_text() if isinstance(source, Path) else source
        sets = list(overrides) + ([(["seed"], str(seed))] if seed is not None else [])
        if seed is not None and any(list(path) == ["seed"] for path, _ in overrides):
            m.refused = "not set: the seed is the run's seed, not a value to set beside it"
            continue
        try:
            m.text = scenario_text.rewrite(text, sets)
            s = scenario.parse(m.text)
        except scenario.ScenarioError as error:
            m.refused = f"refused: {error}"
            continue
        except (scenario_text.Unplaced, ValueError) as error:
            m.refused = f"not set: {error}"
            continue
        m.folder = where / folder_name(s, m.text)
        if not finished(m.folder):
            todo[m.folder.name] = m.text
    before = len({m.folder for m in made if m.folder}) - len(todo)
    said(f"  {len(todo)} run(s) to make, {before} finished before and not made again")
    refusals, errors = {}, []
    if todo:
        run_command()  # loaded once, before the workers are forked
        context = multiprocessing.get_context("fork" if "fork" in multiprocessing.get_all_start_methods() else None)
        pool = context.Pool(min(workers or os.cpu_count() or 1, len(todo)), initializer=quiet)
        try:
            for n, (name, refusal, error) in enumerate(pool.imap_unordered(
                    one, [(text, str(where / name), reports) for name, text in sorted(todo.items())]), 1):
                if refusal:
                    refusals[name] = refusal
                if error:
                    errors.append(f"{name}: {error}")
                said(f"  {n} of {len(todo)} made")
        finally:  # on every path the runs under way stop, and what stopped them is raised as it was
            pool.terminate()
            pool.join()
    if errors:
        raise CouldNotRun("; ".join(errors))
    for m in made:
        if m.folder is not None and m.folder.name in todo:
            m.ran = True
        if m.folder is not None and m.folder.name in refusals:
            m.refused, m.folder = refusals[m.folder.name], None
    return made


# --- the table and the chart ------------------------------------------------------

def figures_of(names: list[str]) -> list[str]:
    return [f for n in names for f in measures.MEASURES[n].figures]


def rows(points: list[tuple[str, ...]], made: list[list[Made]], names: list[str], node: str | None,
         window: tuple[int | None, int | None] = (None, None)) -> list[dict]:
    """One row per grid point, in the grid's order: its outcomes, the
    candidate its runs' records name (None for the rulebook's), the rounds
    measured (`window`, a to b, each None for the file's first or last) and,
    for each figure, its mean, least and largest over the point's seeds.
    Each run is read by measures.read_rounds: its round lines, not its acts."""
    out = []
    for values, runs in zip(points, made):
        row = {"values": values, "seeds": [m.seed for m in runs], "runs": [m.folder.name for m in runs if m.folder],
               "outcomes": "", "candidate": None, "figures": {}, "window": None}
        refused = sorted({m.refused for m in runs if m.refused})
        got: dict[str, list[Fraction]] = {f: [] for f in figures_of(names)}
        codes: dict[str, int] = {}
        for m in runs:
            if m.folder is None:
                continue
            r = measures.read_rounds(m.folder)
            codes[r.run["outcome"]["code"]] = codes.get(r.run["outcome"]["code"], 0) + 1
            row["candidate"] = row["candidate"] or r.run.get("candidate")  # a point's runs differ in the seed alone
            row["window"] = (window[0] or 1, window[1] or r.s.rounds)
            for measure in measures.measured(r, names, node, row["window"]).values():
                for f, x in measure.items():
                    if f != "by_round" and x is not None:
                        got[f].append(x)
        row["codes"] = codes
        row["refused"] = refused
        row["outcomes"] = "; ".join([f"{c} {n}" for c, n in sorted(codes.items())] + refused)
        row["figures"] = {f: (sum(xs) / len(xs), min(xs), max(xs)) if xs else (None, None, None)
                          for f, xs in got.items()}
        out.append(row)
    return out


def rounds_of(table: list[dict]) -> str:
    """The rounds the table's figures are over, in words."""
    windows = sorted({row["window"] for row in table if row["window"]})
    if len(windows) == 1:
        return f"rounds {windows[0][0]} to {windows[0][1]}"
    return "each row's rounds, from_round to to_round" if windows else "the file's rounds"


def label(name: str, keys: list[str], row: dict) -> str:
    return ", ".join(f"{k} {v}" for k, v in zip(keys, row["values"])) or name


def under(name: str, keys: list[str], table: list[dict]) -> list[str]:
    """For each candidate the rows ran under, the sentence that names it and the rows it holds."""
    named = dict.fromkeys(row["candidate"] for row in table if row["candidate"])
    return [f"{scenario.candidate_said(c)}. Its rows: "
            + "; ".join(label(name, keys, row) for row in table if row["candidate"] == c) + "." for c in named]


def header(keys: list[str], names: list[str]) -> list[str]:
    return [*keys, "seeds", "outcomes", "candidate", "candidate_says", "from_round", "to_round",
            *(f"{f}_{w}" for f in figures_of(names) for w in ("mean", "min", "max")), "runs"]


def table_csv(keys: list[str], names: list[str], table: list[dict]) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(header(keys, names))
    for row in table:
        w.writerow([*row["values"], " ".join(map(str, row["seeds"])), row["outcomes"], row["candidate"] or "",
                    scenario.CANDIDATE_SAYS if row["candidate"] else "", *(row["window"] or ("", "")),
                    *(measures.shown(x) for f in figures_of(names) for x in row["figures"][f]), " ".join(row["runs"])])
    return out.getvalue()


STYLE = ("body{font:14px/1.4 system-ui,sans-serif;margin:24px;color:#1f2328}table{border-collapse:collapse}"
         "th,td{border:1px solid #d0d7de;padding:4px 8px;text-align:right}th{background:#f6f8fa}"
         "td.t,th.t{text-align:left}")


def page(title: str, said: str, body: str, marked: list[str]) -> str:
    return (f"<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\"><title>{html.escape(title)}</title>"
            f"<style>{STYLE}</style></head>\n<body><h1>{html.escape(title)}</h1><p>{html.escape(said)}</p>\n"
            + "".join(f"<p>{html.escape(x)}</p>\n" for x in marked) + f"{body}\n</body></html>\n")


def table_html(name: str, keys: list[str], names: list[str], table: list[dict], node: str | None) -> str:
    figs = figures_of(names)
    head = "".join(f'<th class="t">{html.escape(k)}</th>' for k in keys) + '<th class="t">seeds</th><th class="t">outcomes</th>'
    head += "".join(f"<th>{html.escape(f)}<br>mean (min to max)</th>" for f in figs)
    body = []
    for row in table:
        cells = "".join(f'<td class="t">{html.escape(v)}</td>' for v in row["values"])
        cells += f'<td class="t">{" ".join(map(str, row["seeds"]))}</td><td class="t">{html.escape(row["outcomes"])}</td>'
        for f in figs:
            mean, lo, hi = row["figures"][f]
            cells += f"<td>{measures.shown(mean)} ({measures.shown(lo)} to {measures.shown(hi)})</td>" if mean is not None else "<td></td>"
        body.append(f"<tr>{cells}</tr>")
    said = (f"Each row is one grid point of {name}, run the fast way at each seed; each figure is its mean over the"
            f" seeds, with the least and the largest. Every figure is a share of 1, over {rounds_of(table)}: "
            + "; ".join(f"{m}, {measures.MEASURES[m].says}" for m in names)
            + (f" ({node})" if node and "reward_share" in names else "") + ".")
    return page(f"{name}: the sweep", said, f"<table><tr>{head}</tr>\n" + "\n".join(body) + "\n</table>",
                under(name, keys, table))


def chart_html(name: str, keys: list[str], names: list[str], table: list[dict]) -> str:
    """The first figure by grid point: a dot at its mean over the seeds and a
    line from the least to the largest, on a scale of 0 to 1. Inline SVG."""
    fig = figures_of(names)[0]
    left, width, row_h, top = 260, 440, 24, 30
    height = top + row_h * len(table) + 30
    x = lambda v: left + float(v) * width  # noqa: E731
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{left + width + 40}" height="{height}"'
             f' font-family="system-ui,sans-serif" font-size="12">']
    for t in range(0, 11, 2):
        at = x(Fraction(t, 10))
        parts.append(f'<line x1="{at:.1f}" y1="{top - 10}" x2="{at:.1f}" y2="{height - 25}" stroke="#d0d7de"/>'
                     f'<text x="{at:.1f}" y="{height - 10}" text-anchor="middle">{t / 10:.1f}</text>')
    for i, row in enumerate(table):
        y = top + row_h * i + row_h / 2
        parts.append(f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end">{html.escape(label(name, keys, row))}</text>')
        mean, lo, hi = row["figures"][fig]
        if mean is None:
            parts.append(f'<text x="{left + 4}" y="{y + 4:.1f}" fill="#57606a">{html.escape(row["outcomes"])}</text>')
            continue
        parts.append(f'<line x1="{x(lo):.1f}" y1="{y:.1f}" x2="{x(hi):.1f}" y2="{y:.1f}" stroke="#0969da" stroke-width="2"/>'
                     f'<circle cx="{x(mean):.1f}" cy="{y:.1f}" r="4" fill="#0969da"><title>{measures.shown(mean)}'
                     f' ({measures.shown(lo)} to {measures.shown(hi)})</title></circle>')
    parts.append("</svg>")
    measure = next(m for m in names if fig in measures.MEASURES[m].figures)
    said = (f"{fig}: {measures.MEASURES[measure].says}, by grid point of {name}, over {rounds_of(table)}: the dot is"
            " the mean over the seeds, the line runs from the least to the largest.")
    return page(f"{name}: {fig}", said, "".join(parts), under(name, keys, table))


def write(path: Path, text: str) -> None:
    """A file written whole, by rename."""
    part = path.with_name(f".{path.name}{PART}")
    part.write_text(text)
    os.replace(part, path)
