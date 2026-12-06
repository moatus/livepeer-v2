"""A study's scorecard and page, as formats/README.md lays them out: its grid
run the fast way by the sweep's runner, every figure read from each run
folder by simulator/measures.py's FIGURES, the differences and seed ranges,
the digest, and the page a person reads.

`run_cells` hands every cell's text to sweep.run_all, which makes each run
as `run --fast` does, in parallel; `build` reads the run folders into a
scorecard, or refuses NOT_RECONCILED or CLOCK_DIFFERS; `current` says
whether a folder's scorecard is of its inputs and its digest its figures';
`compare` gives each figure a rerun gave otherwise; `page` draws the page.
Nothing here computes a figure: each is the registry's.
"""
from __future__ import annotations

import hashlib
import html
import json
import multiprocessing
import os
import subprocess
import tomllib
from pathlib import Path

import folder  # puts simulator/ on the path
import measures  # noqa: E402
import record  # noqa: E402
import scenario  # noqa: E402
import sweep  # noqa: E402

HERE = Path(__file__).resolve().parent
FORMAT = 1
SCORECARD, PAGE = "scorecard.json", "page.html"
SETTING_REFUSED = folder.SETTING_REFUSED
NOT_RECONCILED, CLOCK_DIFFERS, SCORECARD_DIFFERS = "NOT_RECONCILED", "CLOCK_DIFFERS", "SCORECARD_DIFFERS"
NUMBERS = ("count", "micro_usdc", "wei", "millionths")
NOT_RUN, DRAFT = "not run", "draft"


class CouldNotRun(Exception):
    """A reason of the machine, not of the study."""


def refused(code: str, detail: str, cell: str | None = None, cause: str | None = None) -> folder.Refused:
    return folder.Refused(code, detail, cell, cause)


# --- running ----------------------------------------------------------------------

def before_running(study: folder.Study) -> None:
    """What refuses a cell before anything runs: the scenario reader's
    refusal of a cell's text, a candidate this checkout does not hold
    (NO_CANDIDATE) among them, the first cell refused in the cells' order.
    So a refused study leaves no run."""
    for c in study.cells:
        try:
            scenario.parse(c.text)
        except scenario.ScenarioError as error:
            raise refused(SETTING_REFUSED, f"{c.name}: {error.code}: {error}", c.name, error.code) from None


def run_cells(study: folder.Study, into: Path, said=print) -> list[Path]:
    """Every cell run the fast way into <into>/runs/ by the sweep's runner: one
    run folder per cell, in the cells' order. A run the fast world refuses is
    SETTING_REFUSED; one that ends INCOMPLETE is NOT_RECONCILED."""
    try:
        made = sweep.run_all([(c.text, [], None) for c in study.cells], into, said=said)
    except sweep.CouldNotRun as error:
        raise CouldNotRun(str(error)) from None
    for c, m in zip(study.cells, made):
        if m.refused is None:
            continue
        if m.refused.startswith(record.INCOMPLETE):
            raise refused(NOT_RECONCILED, f"{c.name}: its run ended {m.refused}")
        said_ = m.refused.removeprefix("refused: ")
        why = said_.split(":", 1)[0] if ":" in said_ else "REFUSED"
        raise refused(SETTING_REFUSED, f"{c.name}: {said_}", c.name, why)
    return [m.folder for m in made]


def core() -> str:
    """The commit of the checkout that runs."""
    try:
        out = subprocess.run(["git", "-C", str(HERE), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        raise CouldNotRun(f"the checkout's commit cannot be read: {error}") from None
    return out.stdout.strip()


# --- the scorecard ----------------------------------------------------------------

def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(study: folder.Study) -> dict:
    return {"study.toml": sha256(study.folder / folder.STUDY),
            "settings": [{"name": s.name, "scenario": s.scenario, "sha256": sha256(study.folder / s.scenario)}
                         for s in sorted(study.settings, key=lambda s: s.name)]}


def encoded(x: object, unit: str) -> object:
    """A figure as the scorecard writes it: wei as a decimal string, a null
    with its reason, a figure by owner as rows."""
    if isinstance(x, measures.Null):
        return {"value": None, "why": x.why, "note": x.note}
    if isinstance(x, dict):
        return {"rows": {k: encoded(v, unit) for k, v in x.items()}}
    return str(x) if unit == "wei" else x


def null(x: object) -> bool:
    return isinstance(x, dict) and "why" in x and x.get("value", 0) is None


def price(text: str) -> object:
    """The cell's price: its scenario's [buyback] as it holds it, the pool's
    micro-USDC per LPT, floored, and its traders' names; or none."""
    doc = tomllib.loads(text)
    b = doc.get("buyback")
    if b is None:
        return "none"
    return {"buyback": b, "micro_usdc_per_lpt": b["pool_usdc_micro_usdc"] // b["pool_lpt"],
            "traders": [t["name"] for t in doc.get("traders", [])]}


def build(study: folder.Study, folders: list[Path], commit: str) -> dict:
    """The scorecard of the study's cells, read from their run folders, in
    the cells' order. NOT_RECONCILED when a run ended other than RECONCILED;
    CLOCK_DIFFERS when a variant's run starts on another chain round than its
    baseline's."""
    runs = []
    for c, f in zip(study.cells, folders):
        run = json.loads((f / "run.json").read_text())
        if run["outcome"]["code"] != record.RECONCILED:
            raise refused(NOT_RECONCILED, f"{c.name}: its run ended {run['outcome']['code']}"
                          f" ({run['outcome'].get('detail') or 'no detail'}); no scorecard is written")
        runs.append(run)
    first = {(c.setting, c.seed): run["first_chain_round"] for c, run in zip(study.cells, runs) if c.variant is None}
    for c, run in zip(study.cells, runs):
        b = first[(c.setting, c.seed)]
        if run["first_chain_round"] != b:
            raise refused(CLOCK_DIFFERS, f"{c.name} starts on chain round {run['first_chain_round']} and its baseline on"
                          f" {b}: a changed [deployment] value is announced with notice, so a cell that changes one"
                          " starts later and mints otherwise. The fix: give the setting's file a [deployment] value"
                          " that is not the rulebook's and that the cast does not exercise (validator_set_size, where"
                          " no validator is named), so that every cell announces one and starts on the same round")
    cells = []
    for c, f, run, got in zip(study.cells, folders, runs, scored(folders)):
        figures = {k: encoded(got[k], e.unit) for k, e in measures.FIGURES.items()}
        candidate = run.get("candidate")
        cells.append({"setting": c.setting, "variant": c.variant, "seed": c.seed, "candidate": candidate,
                      "candidate_says": scenario.CANDIDATE_SAYS if candidate is not None else None, "run": f.name,
                      "outcome": run["outcome"]["code"], "rulebook": run["rulebook"],
                      "first_chain_round": run["first_chain_round"], "rounds": run["rounds"],
                      "warnings": [w["code"] for w in run.get("warnings", [])],
                      "set": [{"path": p.path, "by": p.by, "baseline": p.baseline, "value": p.value} for p in c.set],
                      "price": price(c.text), "figures": figures})
    card = {"format": FORMAT, "inputs": inputs(study), "core": commit,
            "entries": [{"key": e.key, "unit": e.unit, "how": e.how, "from": e.reads, "assumes": e.assumes,
                         "rows": e.rows} for e in measures.FIGURES.values()],
            "cells": cells, "differences": differences(cells)}
    card["ranges"] = ranges(study, cells, card["differences"])
    card["digest"] = digest(card)
    return card


def scored(folders: list[Path]) -> list[dict]:
    """Each run folder's figures by the registry, in order: read in parallel,
    as the sweep makes its runs, since reading a large cast's record and
    accounts takes seconds."""
    if len(folders) < 2:
        return [measures.scored(f) for f in folders]
    context = multiprocessing.get_context("fork" if "fork" in multiprocessing.get_all_start_methods() else None)
    pool = context.Pool(min(os.cpu_count() or 1, len(folders)), initializer=sweep.quiet)
    try:
        return pool.map(measures.scored, folders)
    finally:
        pool.terminate()
        pool.join()


def difference(e: measures.Figure, b: object, v: object) -> object:
    """The variant's figure less the baseline's, in the figure's encoding."""
    if e.unit == "word":
        return {"baseline": b, "variant": v}
    if not e.rows or null(b) and null(v):
        return subtract(e.unit, b, v)
    rb, rv = ({} if null(x) else x["rows"] for x in (b, v))
    return {"rows": {o: subtract(e.unit, rb[o], rv[o]) if o in rb and o in rv else
                     {"value": None, "why": measures.NOT_APPLICABLE,
                      "note": f"{o} is no owner in the {'baseline' if o not in rb else 'variant'}"}
                     for o in [*rb, *(o for o in rv if o not in rb)]}}


def subtract(unit: str, b: object, v: object) -> object:
    if null(v):
        return v
    if null(b):
        return b
    d = int(v) - int(b)
    return str(d) if unit == "wei" else d


def differences(cells: list[dict]) -> list[dict]:
    base = {(c["setting"], c["seed"]): c for c in cells if c["variant"] is None}
    return [{"setting": c["setting"], "variant": c["variant"], "seed": c["seed"],
             "figures": {k: difference(e, base[(c["setting"], c["seed"])]["figures"][k], c["figures"][k])
                         for k, e in measures.FIGURES.items()}}
            for c in cells if c["variant"] is not None]


def spread(xs: list[object]) -> object:
    """The lowest and highest of a figure over seeds, or the first null."""
    for x in xs:
        if null(x):
            return x
    lo, hi = min(xs, key=int), max(xs, key=int)
    return {"lowest": lo, "highest": hi}


def range_of(e: measures.Figure, xs: list[object], seeds: list[int]) -> object:
    if not e.rows:
        return spread(xs)
    for x in xs:
        if null(x):
            return x
    owners = list(dict.fromkeys(o for x in xs for o in x["rows"]))
    return {"rows": {o: spread([x["rows"].get(o, {"value": None, "why": measures.NOT_APPLICABLE,
                                                  "note": f"{o} is no owner at seed {seed}"})
                                for x, seed in zip(xs, seeds)]) for o in owners}}


def ranges(study: folder.Study, cells: list[dict], diffs: list[dict]) -> list[dict]:
    numbers = [(k, e) for k, e in measures.FIGURES.items() if e.unit in NUMBERS]
    by_cell = {(d["setting"], d["variant"], d["seed"]): d for d in diffs}
    out = []
    for s in study.settings:
        for v in (None, *(v.name for v in study.variants)):
            mine = [c for c in cells if c["setting"] == s.name and c["variant"] == v]
            seeds = [c["seed"] for c in mine]
            figures = {k: range_of(e, [c["figures"][k] for c in mine], seeds) for k, e in numbers}
            diff = None if v is None else {
                k: range_of(e, [by_cell[(s.name, v, seed)]["figures"][k] for seed in seeds], seeds) for k, e in numbers}
            out.append({"setting": s.name, "variant": v, "seeds": seeds, "figures": figures, "differences": diff})
    return out


def digest(card: dict) -> str:
    """SHA-256 of the inputs, the cells' figures and the differences, as JSON
    with sorted keys and no white space."""
    covered = {"inputs": card["inputs"],
               "cells": [{k: c[k] for k in ("setting", "variant", "seed", "figures")} for c in card["cells"]],
               "differences": card["differences"]}
    return hashlib.sha256(json.dumps(covered, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def current(study: folder.Study) -> dict | None:
    """The folder's scorecard when it is of the folder's inputs, None when
    there is none or it is of other inputs; SCORECARD_DIFFERS when its
    digest is not its figures'."""
    path = study.folder / SCORECARD
    if not path.exists():
        return None
    try:
        card = json.loads(path.read_text(encoding="utf-8"))
        if card["inputs"] != inputs(study):
            return None
        ok = digest(card) == card["digest"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise refused(SCORECARD_DIFFERS, f"{SCORECARD} cannot be read as a scorecard: {error}") from None
    if not ok:
        raise refused(SCORECARD_DIFFERS, f"{SCORECARD}'s digest {card['digest']} is not its figures', {digest(card)}")
    return card


def cell_name(c: dict) -> str:
    return f"{c['setting']}/{c['variant'] or folder.BASELINE}/{c['seed']}"


MARK = ("candidate", "candidate_says")  # a cell's rule set, compared as a figure though outside the digest


def compare(card: dict, again: dict) -> list[dict]:
    """Each figure of each cell the rerun gave otherwise, every value and
    every null's reason, and each cell's candidate and its sentence, as the
    rerun note writes it: {cell, figure, scorecard, rerun}, the values as
    JSON text. Cells are matched by name, and a cell one side lacks differs
    in every figure, its absent side `null` (no figure is a bare null)."""
    text = lambda x: json.dumps(x, sort_keys=True, separators=(",", ":"))  # noqa: E731
    mine = {cell_name(c): {**c["figures"], **{k: c.get(k) for k in MARK}} for c in card["cells"]}
    rerun = {cell_name(c): {**c["figures"], **{k: c[k] for k in MARK}} for c in again["cells"]}
    out = []
    for name in dict.fromkeys([*rerun, *mine]):
        a, b = mine.get(name, {}), rerun.get(name, {})
        for k in dict.fromkeys([*a, *b]):
            if text(a.get(k)) != text(b.get(k)):
                out.append({"cell": name, "figure": k, "scorecard": text(a.get(k)), "rerun": text(b.get(k))})
    return out


def facts(study: folder.Study, card: dict) -> dict:
    return {"cells": len(card["cells"]), "seeds": list(study.seeds), "settings": [
        {"name": s.name, "price": next(c["price"] for c in card["cells"]
                                       if c["setting"] == s.name and c["variant"] is None)} for s in study.settings],
        "variants": [v.name for v in study.variants], "core": card["core"], "digest": card["digest"]}


def under(cells: list[dict]) -> dict[str, int]:
    """Each candidate the cells ran under, as their records say, and how many of them did."""
    return {name: [c["candidate"] for c in cells].count(name)
            for name in dict.fromkeys(c["candidate"] for c in cells if c["candidate"] is not None)}


def candidates(card: dict) -> list[dict] | None:
    return [{"name": n, "says": scenario.CANDIDATE_SAYS} for n in under(card["cells"])] or None


# --- the page ---------------------------------------------------------------------

def amount(x: object) -> str:
    return f"{int(x):,}"


def shown(x: object, e: measures.Figure) -> str:
    if x is None:
        return ""
    if null(x):
        return f'<span title="{html.escape(x["note"])}">{x["why"].replace("_", " ")}</span>'
    if isinstance(x, dict) and "rows" in x:
        return "<br>".join(f"{html.escape(o)}: {shown(v, e)}" for o, v in x["rows"].items()) or "none"
    if isinstance(x, dict) and "lowest" in x:
        lo, hi = amount(x["lowest"]), amount(x["highest"])
        return lo if lo == hi else f"{lo} to {hi}"
    if isinstance(x, dict) and "baseline" in x:
        return f"{shown(x['baseline'], e)} / {shown(x['variant'], e)}"
    if e.unit == "word" or isinstance(x, str) and not x.lstrip("-").isdigit():
        return html.escape(str(x))
    return amount(x)


def across(e: measures.Figure, xs: list[object], spread_: object) -> str:
    """A figure over a column's seeds: its value at one seed, else its lowest
    to highest, or a word's values in turn."""
    if len(xs) == 1:
        return shown(xs[0], e)
    if spread_ is not None:
        return shown(spread_, e)
    return "<br>".join(dict.fromkeys(shown(x, e) for x in xs))


def margin(kept: object, cost: object) -> str:
    if null(kept) or null(cost):
        return shown(kept if null(kept) else cost, measures.FIGURES["no_stake.kept_micro_usdc"])
    return f"{amount(kept)} − {amount(cost)} = {amount(int(kept) - int(cost))}"


def page(study: folder.Study, card: dict) -> str:
    """The comparison, for a person: the question, each setting's price, the
    variants and what each changed, and each setting's figures by baseline
    and variant, with differences and seed ranges. Of the scorecard alone."""
    e_of = measures.FIGURES
    cells = card["cells"]
    diffs = {(d["setting"], d["variant"], d["seed"]): d for d in card["differences"]}
    rng = {(x["setting"], x["variant"]): x for x in card["ranges"]}
    parts = [f"<p>{html.escape(study.decision)}</p>",
             f"<p>{len(cells)} cells: {len(study.settings)} setting(s), the baseline and {len(study.variants)}"
             f" variant(s), seeds {', '.join(map(str, study.seeds))}, each run the fast way;"
             f" every run {', '.join(sorted({c['outcome'] for c in cells}))}"
             + "".join(f", {n} of them under candidate {html.escape(name)}: {scenario.CANDIDATE_SAYS}"
                       for name, n in under(cells).items())
             + ". Scorecard digest"
             f" <code>{card['digest']}</code>, run on <code>{card['core']}</code>.</p>"]
    parts.append("<h2>Settings</h2><table><tr><th class=\"t\">setting</th><th class=\"t\">says</th>"
                 "<th class=\"t\">price</th></tr>")
    for s in study.settings:
        p = next(c["price"] for c in cells if c["setting"] == s.name and c["variant"] is None)
        said = "none: no [buyback]" if p == "none" else (
            f"{amount(p['micro_usdc_per_lpt'])} micro-USDC per LPT in the pool; [buyback] "
            + html.escape(", ".join(f"{k} = {json.dumps(v)}" for k, v in p["buyback"].items()))
            + f"; traders: {html.escape(', '.join(p['traders'])) or 'none'}")
        parts.append(f'<tr><td class="t">{html.escape(s.name)}</td><td class="t">{html.escape(s.says)}</td>'
                     f'<td class="t">{said}</td></tr>')
    parts.append("</table>")
    if study.variants:
        parts.append("<h2>Variants</h2><table><tr><th class=\"t\">variant</th><th class=\"t\">says</th>"
                     "<th class=\"t\">changes, the baseline's value to the variant's</th></tr>")
        for v in study.variants:
            sets = {}
            for c in cells:
                if c["variant"] == v.name:
                    for x in c["set"]:
                        if x["by"] == "variant":
                            sets[(c["setting"], x["path"])] = x
            changed = "<br>".join(f"{html.escape(s)}: {html.escape(p)} {html.escape(json.dumps(x['baseline']))} to"
                                  f" {html.escape(json.dumps(x['value']))}" for (s, p), x in sets.items())
            if v.candidate:
                changed += f"<br>candidate {html.escape(v.candidate)}: {scenario.CANDIDATE_SAYS}"
            parts.append(f'<tr><td class="t">{html.escape(v.name)}</td><td class="t">{html.escape(v.says)}</td>'
                         f'<td class="t">{changed}</td></tr>')
        parts.append("</table>")
    for s in study.settings:
        columns = [None, *(v.name for v in study.variants)]
        head = '<th class="t">figure</th><th class="t">unit</th><th class="t">how</th><th>baseline</th>'
        marks = {v: "".join(f"<br>candidate {html.escape(name)}: {scenario.CANDIDATE_SAYS}" for name in under(
            [c for c in cells if c["setting"] == s.name and c["variant"] == v])) for v in columns[1:]}
        head += "".join(f"<th>{html.escape(v)}{marks[v]}</th><th>{html.escape(v)} less baseline{marks[v]}</th>"
                        for v in columns[1:])
        rows = []
        for key, e in e_of.items():
            row = f'<td class="t">{html.escape(key)}</td><td class="t">{e.unit}</td><td class="t">{e.how}</td>'
            for v in columns:
                mine = [c for c in cells if c["setting"] == s.name and c["variant"] == v]
                row += f"<td>{across(e, [c['figures'][key] for c in mine], rng[(s.name, v)]['figures'].get(key))}</td>"
                if v is not None:
                    ds = [diffs[(s.name, v, c['seed'])]["figures"][key] for c in mine]
                    row += f"<td>{across(e, ds, rng[(s.name, v)]['differences'].get(key))}</td>"
            rows.append(f"<tr>{row}</tr>")
            if key == "no_stake.cost_micro_usdc":
                row = ('<td class="t">no_stake margin: kept less cost</td><td class="t">micro_usdc</td>'
                       '<td class="t">shown here, not in the file</td>')
                for v in columns:
                    mine = [c for c in cells if c["setting"] == s.name and c["variant"] == v]
                    by_seed = lambda fs: "<br>".join(  # noqa: E731
                        (f"seed {c['seed']}: " if len(mine) > 1 else "") + margin(
                            f["no_stake.kept_micro_usdc"], f["no_stake.cost_micro_usdc"]) for c, f in zip(mine, fs))
                    row += f"<td>{by_seed([c['figures'] for c in mine])}</td>"
                    if v is not None:
                        row += f"<td>{by_seed([diffs[(s.name, v, c['seed'])]['figures'] for c in mine])}</td>"
                rows.append(f"<tr>{row}</tr>")
        parts.append(f"<h2>{html.escape(s.name)}</h2><p>Each figure at its seed, or its lowest to highest over the"
                     " seeds; each difference is the variant less the baseline, same setting and seed. USDC and LPT"
                     " are never added.</p>"
                     f"<table><tr>{head}</tr>\n" + "\n".join(rows) + "\n</table>")
    parts.append("<h2>What each figure is read from</h2><table><tr><th class=\"t\">figure</th><th class=\"t\">how</th>"
                 "<th class=\"t\">from</th><th class=\"t\">assumes</th></tr>" + "".join(
                     f'<tr><td class="t">{html.escape(x["key"])}</td><td class="t">{x["how"]}</td>'
                     f'<td class="t">{html.escape(x["from"])}</td><td class="t">{html.escape(x["assumes"] or "")}</td>'
                     "</tr>" for x in card["entries"]) + "</table>")
    parts.append("<h2>Cells</h2><table><tr>" + "".join(
        f'<th class="t">{h}</th>' for h in ("cell", "run", "outcome", "first chain round", "rounds", "warnings",
                                            "rulebook", "candidate")) + "</tr>" + "".join(
        f'<tr><td class="t">{html.escape(cell_name(c))}</td><td class="t">{c["run"]}</td><td class="t">{c["outcome"]}'
        f'</td><td>{c["first_chain_round"]}</td><td>{c["rounds"]}</td><td class="t">{", ".join(c["warnings"])}</td>'
        f'<td class="t">{html.escape(c["rulebook"])}</td><td class="t">'
        f'{html.escape(c["candidate"] + ": " + scenario.CANDIDATE_SAYS) if c["candidate"] else "the rulebook"}</td></tr>'
        for c in cells) + "</table>")
    body = "\n".join(parts)
    title = study.question
    return (f"<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\"><title>{html.escape(title)}</title>"
            f"<style>{sweep.STYLE}</style></head>\n<body><h1>{html.escape(title)}</h1>\n{body}\n</body></html>\n")
