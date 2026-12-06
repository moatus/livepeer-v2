"""A study folder as formats/README.md writes it: its study.toml, its settings'
scenario files and its notes, read and checked without running anything.

`read(folder)` returns the Study, every cell of its grid with the scenario
text it runs, or raises Refused carrying the code. A value set is placed by
the sweep's own paths (simulator/sweep.py, path_of) and the scenario text's
own rewrite (simulator/scenario_text.py), so there is one parser of a path
and one way a value is set. A variant's candidate is the top-level
`candidate` key of its cells' text, and a setting's file names none. What
the reader does not do is the run's: the scenario reader reading each cell,
which refuses a candidate this checkout does not hold, the clock, the
outcome and the scorecard.

Standard library and the simulator's modules only.
"""
from __future__ import annotations

import dataclasses
import datetime
import json
import re
import sys
import tomllib
from pathlib import Path

SIMULATOR = Path(__file__).resolve().parent.parent / "simulator"
if str(SIMULATOR) not in sys.path:
    sys.path.insert(0, str(SIMULATOR))

import scenario_text  # noqa: E402
import sweep  # noqa: E402

STUDY = "study.toml"
SETTINGS = "settings"
NOTES = "notes"
BASELINE = "baseline"  # the baseline's name where a cell is named in text; no variant takes it

STUDY_UNREADABLE = "STUDY_UNREADABLE"
TOO_FEW_RUNS = "TOO_FEW_RUNS"
SETTING_REFUSED = "SETTING_REFUSED"
NOTE_UNREADABLE = "NOTE_UNREADABLE"
NO_FINDING = "NO_FINDING"
NOT_SET = "NOT_SET"  # why a cell is SETTING_REFUSED when a value set is not in its file
CANDIDATE_IN_SETTING = "CANDIDATE_IN_SETTING"  # why, when a setting's file names a candidate: a variant names it

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
MODEL = re.compile(r"[^/\s]+/[^/\s]+")
DIGEST = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
NOTE_FILE = re.compile(r"([1-9][0-9]*)-([a-z]+)-([a-z0-9]+(?:-[a-z0-9]+)*)\.toml")
KINDS = ("finding", "context", "challenge", "rerun", "review", "acceptance")
VERDICTS = ("holds", "holds-if", "does-not-hold")

TOP = {"question": str, "decision": str, "by": str, "model": str, "seeds": list, "settings": list, "variants": list}
TOP_REQUIRED = ("question", "decision", "by", "model", "seeds", "settings")
SETTING = {"name": str, "scenario": str, "says": str, "set": dict}
SETTING_REQUIRED = ("name", "scenario", "says")
VARIANT = {"name": str, "says": str, "set": dict, "candidate": str}
VARIANT_REQUIRED = ("name", "says")

NOTE_COMMON = {"kind": str, "by": str, "model": str, "written": str, "about": str}
NOTE_KEYS = {
    "finding": {"assumes": str, "text": str},
    "context": {"text": str},
    "challenge": {"text": str},
    "rerun": {"same": bool, "commit": str, "differed": list},
    "review": {"verdict": str, "finding": int, "text": str},
    "acceptance": {"text": str},
}
DIFFERED = {"cell": str, "figure": str, "scorecard": str, "rerun": str}


class Refused(Exception):
    """A study folder the reader does not take: its code and what it found.
    A SETTING_REFUSED also carries the cell it names and why: NOT_SET for a
    value the file does not hold, CANDIDATE_IN_SETTING for a setting's file
    that names a candidate, else the scenario reader's code."""

    def __init__(self, code: str, detail: str, cell: str | None = None, cause: str | None = None):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.cell = cell
        self.cause = cause


@dataclasses.dataclass(frozen=True)
class Setting:
    name: str
    scenario: str  # its path in the folder, as study.toml writes it
    says: str
    set: tuple[tuple[str, object], ...]  # (dotted path, value) in the file's order


@dataclasses.dataclass(frozen=True)
class Variant:
    name: str
    says: str
    set: tuple[tuple[str, object], ...]
    candidate: str | None


@dataclasses.dataclass(frozen=True)
class Placed:
    """One value a cell's text sets: its path, the value it replaced and the value run."""
    path: str
    by: str  # "setting" or "variant"
    baseline: object
    value: object


@dataclasses.dataclass(frozen=True)
class Cell:
    setting: str
    variant: str | None  # None for the baseline
    seed: int
    text: str  # the setting's scenario text with every value set and the seed replaced
    set: tuple[Placed, ...]

    @property
    def name(self) -> str:
        return f"{self.setting}/{self.variant or BASELINE}/{self.seed}"


@dataclasses.dataclass(frozen=True)
class Note:
    n: int
    file: str
    kind: str
    by: str
    model: str
    written: str
    about: str
    fields: dict  # the kind's own keys, as the file holds them


@dataclasses.dataclass(frozen=True)
class Study:
    folder: Path
    question: str
    decision: str
    by: str
    model: str
    seeds: tuple[int, ...]
    settings: tuple[Setting, ...]
    variants: tuple[Variant, ...]
    cells: tuple[Cell, ...]  # by setting, then the baseline and each variant, then seed, in the file's order
    notes: tuple[Note, ...]  # by number


def slug(name: str) -> str:
    """A name as a note's file name writes it: lower case, each run of other
    characters than a to z and 0 to 9 one hyphen, none at either end."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def read(folder: Path | str) -> Study:
    """The study in folder, or Refused. The first refusal that applies, in
    this order: STUDY_UNREADABLE, SETTING_REFUSED, TOO_FEW_RUNS,
    NOTE_UNREADABLE, NO_FINDING."""
    folder = Path(folder)
    doc = toml(folder / STUDY, STUDY_UNREADABLE, STUDY)
    table(doc, TOP, TOP_REQUIRED, "study.toml", STUDY_UNREADABLE)
    for key in ("question", "decision"):
        words(doc[key], f"study.toml: {key}", STUDY_UNREADABLE)
    who(doc, "study.toml", STUDY_UNREADABLE)
    seeds = doc["seeds"]
    if not seeds or not all(type(x) is int and x >= 0 for x in seeds):
        raise Refused(STUDY_UNREADABLE, "study.toml: seeds is a list of one or more whole numbers from 0")
    twice(seeds, "study.toml: seed", STUDY_UNREADABLE)
    settings = tuple(setting(folder, i, item) for i, item in enumerate(entries(doc, "settings", 1)))
    variants = tuple(variant(i, item) for i, item in enumerate(entries(doc, "variants", 0)))
    twice([s.name for s in settings], "study.toml: setting name", STUDY_UNREADABLE)
    twice([v.name for v in variants], "study.toml: variant name", STUDY_UNREADABLE)
    cells = tuple(c for s in settings for c in cells_of(folder, s, variants, seeds))
    runs = {c.text for c in cells}  # a variant's candidate is in its text
    if len(runs) < 2:
        raise Refused(TOO_FEW_RUNS, f"{len(cells)} cell(s) are {len(runs)} different run(s): a study compares two"
                      " or more, a run being a scenario text, with its values set and its seed, under one rule set")
    return Study(folder, doc["question"], doc["decision"], doc["by"], doc["model"], tuple(seeds), settings, variants,
                 cells, notes(folder))


# --- study.toml -------------------------------------------------------------------------


def toml(path: Path, code: str, shown: str) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Refused(code, f"{shown}: there is no such file") from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ValueError) as error:
        raise Refused(code, f"{shown}: not TOML: {error}") from None


def table(doc: dict, keys: dict, required: tuple, where: str, code: str) -> None:
    """Every key one the table may hold, of its kind, and every required one there."""
    for key, value in doc.items():
        if key not in keys:
            raise Refused(code, f"{where}: no key {key} is known here")
        kind = keys[key]
        if type(value) is not kind:  # a bool is not a whole number
            raise Refused(code, f"{where}: {key} is a {kind.__name__}")
    for key in required:
        if key not in doc:
            raise Refused(code, f"{where}: {key} is missing")


def words(value: str, where: str, code: str) -> None:
    if not value.strip():
        raise Refused(code, f"{where} is empty")


def who(doc: dict, where: str, code: str) -> None:
    """by is a name with a letter or digit; model is <provider>/<model> or person."""
    if not slug(doc["by"]):
        raise Refused(code, f"{where}: by names no one: it holds no letter or digit")
    if doc["model"] != "person" and not MODEL.fullmatch(doc["model"]):
        raise Refused(code, f"{where}: model is <provider>/<model> or person, not {doc['model']!r}")


def twice(values: list, what: str, code: str) -> None:
    seen = set()
    for value in values:
        if value in seen:
            raise Refused(code, f"{what} {value} is given twice")
        seen.add(value)


def entries(doc: dict, key: str, least: int) -> list[dict]:
    items = doc.get(key, [])
    if len(items) < least or not all(type(item) is dict for item in items):
        raise Refused(STUDY_UNREADABLE, f"study.toml: {key} is a list of tables"
                      + (f", {least} or more" if least else ""))
    return items


def named(item: dict, keys: dict, required: tuple, where: str) -> str:
    table(item, keys, required, where, STUDY_UNREADABLE)
    if not NAME.fullmatch(item["name"]):
        raise Refused(STUDY_UNREADABLE, f"{where}: name is letters, digits, '.', '_' and '-', starting with a"
                      f" letter or digit, not {item['name']!r}")
    words(item["says"], f"{where} {item['name']}: says", STUDY_UNREADABLE)
    return f"{where} {item['name']}"


def setting(folder: Path, i: int, item: dict) -> Setting:
    where = named(item, SETTING, SETTING_REQUIRED, f"study.toml: settings[{i}]")
    path = item["scenario"]
    try:
        root = folder.resolve()
        inside = (folder / SETTINGS).resolve()
        file = (folder / path).resolve()
    except (OSError, RuntimeError, ValueError):
        file = None
    if (Path(path).is_absolute() or file is None or root not in inside.parents or inside not in file.parents
            or root not in file.parents):
        raise Refused(STUDY_UNREADABLE, f"{where}: scenario {path} is not a file in the study's {SETTINGS}/ folder:"
                      " a study names no file outside itself")
    if not file.is_file():
        raise Refused(STUDY_UNREADABLE, f"{where}: scenario {path}: there is no such file")
    return Setting(item["name"], path, item["says"], values(item.get("set"), where))


def variant(i: int, item: dict) -> Variant:
    where = named(item, VARIANT, VARIANT_REQUIRED, f"study.toml: variants[{i}]")
    if item["name"] == BASELINE:
        raise Refused(STUDY_UNREADABLE, f"{where}: {BASELINE} is each setting as written, not a variant")
    if not item.get("set") and "candidate" not in item:
        raise Refused(STUDY_UNREADABLE, f"{where}: a variant gives set, candidate or both")
    candidate = item.get("candidate")
    if candidate is not None and not NAME.fullmatch(candidate):
        raise Refused(STUDY_UNREADABLE, f"{where}: candidate {candidate!r} is not a name")
    return Variant(item["name"], item["says"], values(item.get("set"), where), candidate)


def values(set_: dict | None, where: str) -> tuple[tuple[str, object], ...]:
    """A set table's (path, value) pairs: a value a scenario text can hold, never the seed."""
    out = []
    for path, value in (set_ or {}).items():
        if seed_path(path):
            raise Refused(STUDY_UNREADABLE, f"{where}: set seed: a cell's seed is one of seeds, not a value to set")
        if isinstance(value, bool) or scenario_text.literal(value) is None:
            raise Refused(STUDY_UNREADABLE, f"{where}: set {path}: a value set is a whole number, a string or a"
                          " list of them")
        out.append((path, value))
    return tuple(out)


def seed_path(path: str) -> bool:
    """Whether a path, in either of the sweep's spellings, is the scenario's seed."""
    if path.startswith("["):
        try:
            return json.loads(path) == ["seed"]
        except json.JSONDecodeError:
            return False
    return path == "seed"


# --- the grid ---------------------------------------------------------------------------


def cells_of(folder: Path, s: Setting, variants: tuple[Variant, ...], seeds: list[int]) -> list[Cell]:
    """The setting's cells: its baseline and each variant, at each seed. The
    setting's values are set once in its file, each variant's once in that
    text, then its candidate, and each seed last. A setting's file that
    names a candidate is SETTING_REFUSED: the baseline is the rulebook's."""
    first = f"{s.name}/{BASELINE}/{seeds[0]}"
    text, base = placed((folder / s.scenario).read_text(encoding="utf-8", errors="replace"), s.set, "setting",
                        first, s.scenario)
    if "candidate" in tomllib.loads(text):
        raise Refused(SETTING_REFUSED, f"{first}: {CANDIDATE_IN_SETTING}: {s.scenario} names a candidate: a setting"
                      " is run under the rulebook, and a variant names a candidate", first, CANDIDATE_IN_SETTING)
    out = []
    for v in (None, *variants):
        name = v.name if v else BASELINE
        now, sets = (text, base) if v is None else placed(text, v.set, "variant", f"{s.name}/{name}/{seeds[0]}",
                                                          s.scenario)
        if v is not None and v.candidate is not None:
            now = with_candidate(now, v.candidate)
        for seed in seeds:
            cell = f"{s.name}/{name}/{seed}"
            seeded, _ = placed(now, (('["seed"]', seed),), "seed", cell, s.scenario)
            out.append(Cell(s.name, v.name if v else None, seed, seeded,
                            sets if v is None else base + sets))
    return out


def with_candidate(text: str, candidate: str) -> str:
    """text with the top-level `candidate = "<name>"` added by the scenario
    text's own rewrite, every other character as it was. The rewrite reads
    the whole text once for each line it tries, and a top-level key can only
    be written before the file's first table, so it is given those lines
    alone; the whole text is then read once to confirm, and tried whole if
    it does not read as expected."""
    expected = tomllib.loads(text) | {"candidate": candidate}
    first_table = re.search(r"^[ \t]*\[", text, re.M)
    if first_table is not None:
        head, tail = text[:first_table.start()], text[first_table.start():]
        try:
            out = scenario_text.added(head, ["candidate"], candidate,
                                      tomllib.loads(head) | {"candidate": candidate}) + tail
            if scenario_text.reads_as(out, expected):
                return out
        except (scenario_text.Unplaced, tomllib.TOMLDecodeError, ValueError):
            pass
    return scenario_text.added(text, ["candidate"], candidate, expected)


def placed(text: str, sets: tuple, by: str, cell: str, scenario: str) -> tuple[str, tuple[Placed, ...]]:
    """text with every value set placed as the sweep places a value: each path
    is found in text as it is before any is set, so a value set that renames
    an entry does not move another set's place. A value the file does not
    hold, or a file that is not TOML, is SETTING_REFUSED naming the cell."""
    try:
        doc = tomllib.loads(text)
        places = [scenario_text.concrete(doc, sweep.path_of(path, text)) for path, _ in sets]
        olds = [scenario_text.at(doc, place) for place in places]
        now = scenario_text.rewrite(text, [(place, scenario_text.literal(value, plain=True))
                                           for place, (_, value) in zip(places, sets)])
        after = tomllib.loads(now)
        news = [scenario_text.at(after, place) for place in places]
    except scenario_text.Unplaced as error:
        raise Refused(SETTING_REFUSED, f"{cell}: {NOT_SET}: {error}", cell, NOT_SET) from None
    except (tomllib.TOMLDecodeError, ValueError) as error:
        raise Refused(SETTING_REFUSED, f"{cell}: SCENARIO_UNREADABLE: {scenario} is not TOML: {error}", cell,
                      "SCENARIO_UNREADABLE") from None
    return now, tuple(Placed(path, by, old, new) for (path, _), old, new in zip(sets, olds, news))


# --- notes ------------------------------------------------------------------------------


def notes(folder: Path) -> tuple[Note, ...]:
    """Every note, by number, each as its kind holds it; a review names the
    newest finding about its digest written before it (else NO_FINDING)."""
    where = folder / NOTES
    if not where.exists():
        return ()
    if not where.is_dir():
        raise Refused(NOTE_UNREADABLE, f"{NOTES} is not a folder")
    out = sorted((note(path) for path in where.iterdir()), key=lambda n: n.n)
    twice([n.n for n in out], "notes: number", NOTE_UNREADABLE)
    for n in out:
        if n.kind != "review":
            continue
        newest = max((f.n for f in out if f.kind == "finding" and f.about == n.about and f.n < n.n), default=None)
        if n.fields["finding"] != newest:
            raise Refused(NO_FINDING, f"notes/{n.file}: finding {n.fields['finding']} is not the newest finding"
                          f" about {n.about} written before it" + (f", {newest}" if newest else ", which is none"))
    return tuple(out)


def note(path: Path) -> Note:
    name = path.name
    m = NOTE_FILE.fullmatch(name)
    if not path.is_file() or m is None or m.group(2) not in KINDS:
        raise Refused(NOTE_UNREADABLE, f"notes/{name}: a note is a file <n>-<kind>-<by>.toml, its kind one of"
                      f" {', '.join(KINDS)}")
    shown = f"notes/{name}"
    doc = toml(path, NOTE_UNREADABLE, shown)
    kind = doc.get("kind")
    if kind != m.group(2):
        raise Refused(NOTE_UNREADABLE, f"{shown}: kind is {kind!r}, and its file name says {m.group(2)}")
    table(doc, NOTE_COMMON | NOTE_KEYS[kind], tuple(NOTE_COMMON) + tuple(NOTE_KEYS[kind]), shown, NOTE_UNREADABLE)
    who(doc, shown, NOTE_UNREADABLE)
    if slug(doc["by"]) != m.group(3):
        raise Refused(NOTE_UNREADABLE, f"{shown}: by is {doc['by']!r}, which its file name writes {slug(doc['by'])}")
    try:
        if datetime.date.fromisoformat(doc["written"]).isoformat() != doc["written"]:
            raise ValueError
    except ValueError:
        raise Refused(NOTE_UNREADABLE, f"{shown}: written is a date, YYYY-MM-DD") from None
    if not DIGEST.fullmatch(doc["about"]):
        raise Refused(NOTE_UNREADABLE, f"{shown}: about is a scorecard's digest, 64 lower-case hex digits")
    for key in ("text", "assumes"):
        if key in doc:
            words(doc[key], f"{shown}: {key}", NOTE_UNREADABLE)
    if kind == "review":
        if doc["verdict"] not in VERDICTS:
            raise Refused(NOTE_UNREADABLE, f"{shown}: verdict is one of {', '.join(VERDICTS)}")
        if doc["finding"] < 1:
            raise Refused(NOTE_UNREADABLE, f"{shown}: finding is a note's number, from 1")
    if kind == "rerun":
        if not COMMIT.fullmatch(doc["commit"]):
            raise Refused(NOTE_UNREADABLE, f"{shown}: commit is 40 lower-case hex digits")
        for i, item in enumerate(doc["differed"]):
            if type(item) is not dict:
                raise Refused(NOTE_UNREADABLE, f"{shown}: differed is a list of tables")
            table(item, DIFFERED, tuple(DIFFERED), f"{shown}: differed[{i}]", NOTE_UNREADABLE)
        if doc["same"] != (not doc["differed"]):
            raise Refused(NOTE_UNREADABLE, f"{shown}: same is true exactly when no figure differed")
    fields = {k: v for k, v in doc.items() if k not in NOTE_COMMON}
    return Note(int(m.group(1)), name, kind, doc["by"], doc["model"], doc["written"], doc["about"], fields)
