#!/usr/bin/env python3
"""./dev: the one front door for livepeer-v2. The commands are listed in
AGENTS.md.

Standard library only. Everything this file knows about seams comes from the
two tables in SEAMS.md.

Exit codes: 0 passed, 1 failed, 2 something did not run, 64 usage.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent

# A folder that holds code checks itself: `<folder>/check` is the fast check
# and `<folder>/qualify` the heavy one. `./dev` only finds and runs them.
CODE_DIRS = ("tools", "calculator", "contracts", "programs", "demo", "simulator", "studies")
# A folder with no heavy checks says so here, with the reason: ./dev qualify
# shows it as n/a with that reason, never as passed, and fails if such a
# folder has a qualify script after all. Any other folder that holds code
# needs one.
NO_QUALIFY = {
    "tools": "no heavy checks: its fast check runs all of its self-tests",
    "calculator": "no heavy checks: its fast check already runs every shared example and its"
                  " unit tests, and nothing slower exists for it",
    "demo": "its long run is ./dev demo, run on its own: every night and when a stage closes",
    "simulator": "no heavy checks: its fast check reads every format example and wrong file, and a"
                 " simulation on a local chain is a run of its own",
    "studies": "no heavy checks: its fast check reads every format example and wrong file and runs"
               " the shipped study again in the fast way",
}
QUALIFY_DIRS = tuple(folder for folder in CODE_DIRS if folder not in NO_QUALIFY)

# A planning label names the plan, not the thing (AGENTS.md, "Names say what
# a thing is"): a decision or spec number, or a numbered stage, mission or
# phase. Like the door rules, the search is crude: it catches the plain forms
# in every file's name and text, and review catches the rest.
PLANNING_LABEL = re.compile(r"\b[DS]-\d+\b|[Ss]tage[ _-]?\d|[Mm]ission[ _-]?\d|[Pp]hase[ _-]?\d")
# A file whose text the search does not read, with the reason. Its name is
# still read.
NAMING_EXEMPT = {
    "tools/test_dev.py": "it seeds commit trailers, the one place a decision is named, and this search's"
                         " own failures",
}

PASSED, FAILED, NOT_RUN, NA = "passed", "failed", "not_run", "n/a"


def git(*args: str, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if check and done.returncode != 0:
        sys.exit(f"dev: git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


# --- the seam map -----------------------------------------------------------


def table(name: str, text: str | None = None) -> list[dict[str, str]]:
    if text is None:
        text = (ROOT / "SEAMS.md").read_text()
    found = re.search(rf"<!-- BEGIN {name} -->\n(.*?)<!-- END {name} -->", text, re.S)
    if not found:
        sys.exit(f"dev: SEAMS.md has no {name} table")
    lines = [line for line in found.group(1).splitlines() if line.strip().startswith("|")]
    cells = [[c.strip() for c in line.strip().strip("|").split("|")] for line in lines]
    head = [h.lower() for h in cells[0]]
    rows = []
    for row in cells[2:]:
        if len(row) != len(head):
            sys.exit(f"dev: SEAMS.md {name}: a row has {len(row)} cells, expected {len(head)}")
        rows.append(dict(zip(head, row)))
    return rows


def ticks(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell)


def seams(text: str | None = None) -> list[dict]:
    rows = table("SEAM MAP", text)
    for row in rows:
        row["patterns"] = ticks(row["paths"])
        if row["review"] not in ("owner", "council", "agent") or row["freeze"] not in ("yes", "no"):
            sys.exit(f"dev: SEAMS.md seam '{row['seam']}': review must be owner, council or agent, freeze yes or no")
        if not row["patterns"]:
            sys.exit(f"dev: SEAMS.md seam '{row['seam']}' names no path")
    return rows


def seams_at(commit: str) -> list[dict]:
    """The seam map as it was at a commit, so a change cannot route itself."""
    text = git("show", f"{commit}:SEAMS.md", check=False)
    return seams(text) if text.strip() else seams()


def seam_of(path: str, rows: list[dict]) -> dict | None:
    """The seam with the longest matching path wins."""
    best, best_len = None, -1
    for row in rows:
        for pattern in row["patterns"]:
            if pattern.endswith("/"):
                hit = path.startswith(pattern)
            else:
                hit = fnmatch.fnmatchcase(path, pattern)
            if hit and len(pattern) > best_len:
                best, best_len = row, len(pattern)
    return best


def files() -> list[str]:
    """Tracked files plus new ones not ignored, that exist on disk."""
    out = git("ls-files", "-co", "--exclude-standard", "-z")
    return sorted({f for f in out.split("\0") if f and (ROOT / f).is_file()})


# --- checks -----------------------------------------------------------------


def research_dir() -> Path | None:
    named = os.environ.get("LP2_RESEARCH")
    if named:
        return Path(named)
    candidates = [ROOT.parent / "lp2-research"]
    link = ROOT / ".agents" / "roster.md"
    if link.exists():  # a worktree reaches the workspace through its links
        candidates.append(link.resolve().parent.parent / "lp2-research")
    for candidate in candidates:
        if (candidate / "AGENTS.md").is_file():
            return candidate
    return None


def check_cover(paths: list[str], rows: list[dict]) -> tuple[str, str, list[str]]:
    name = "every file belongs to a seam"
    lost = [p for p in paths if seam_of(p, rows) is None]
    if lost:
        shown = [f"no seam owns {p}" for p in lost[:10]]
        if len(lost) > 10:
            shown.append(f"and {len(lost) - 10} more")
        shown.append("add a row to SEAMS.md (routed to the owner) or move the file")
        return name, FAILED, shown
    return name, PASSED, []


def door_hits(paths: list[str]) -> list[dict]:
    """For each door rule: matches inside its allowed place, and outside it."""
    results = []
    for rule in table("ONLY-HERE RULES"):
        pattern = re.compile(ticks(rule["pattern"])[0])
        within, allowed = ticks(rule["within"])[0], ticks(rule["only in"])[0]
        inside, outside = 0, []
        for path in paths:
            if not path.startswith(within):
                continue
            text = (ROOT / path).read_text(errors="ignore")
            for number, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    if path.startswith(allowed):
                        inside += 1
                    else:
                        outside.append(f"{path}:{number}")
        results.append({"rule": rule["rule"], "allowed": allowed, "why": rule["why"], "inside": inside, "outside": outside})
    return results


def check_doors(paths: list[str]) -> list[tuple[str, str, list[str]]]:
    out = []
    for hit in door_hits(paths):
        name = f"door rule {hit['rule']}"
        if hit["outside"]:
            detail = [f"{where} is outside {hit['allowed']}" for where in hit["outside"][:10]]
            detail.append(f"{hit['why']}. Move it behind the door, or propose a change to SEAMS.md.")
            out.append((name, FAILED, detail))
        else:
            out.append((name, PASSED, []))
    return out


def check_components(kind: str) -> list[tuple[str, str, list[str]]]:
    out = []
    for folder in CODE_DIRS:
        name = f"{folder}/{kind}"
        base = ROOT / folder
        if not base.is_dir() or not any(base.iterdir()):
            out.append((name, NA, ["nothing built here yet"]))
            continue
        if kind == "qualify" and folder in NO_QUALIFY:
            if (base / kind).exists():
                out.append((name, FAILED, [f"tools/dev.py says {folder}/ has no heavy checks, but {name} exists:"
                                           " remove one or the other"]))
            else:
                out.append((name, NA, [NO_QUALIFY[folder]]))
            continue
        if folder == "tools" and os.environ.get("LP2_DEV_SELFTEST"):
            out.append((name, NA, ["skipped inside the self-test"]))
            continue
        script = base / kind
        if not script.is_file():
            out.append((name, NOT_RUN, [f"{folder}/ holds code but has no {kind} script"]))
            continue
        if not os.access(script, os.X_OK):
            out.append((name, FAILED, [f"{name} is not executable"]))
            continue
        started = time.time()
        done = subprocess.run([str(script)], cwd=base, capture_output=True, text=True)
        took = f"{time.time() - started:.1f}s"
        if done.returncode == 0:
            # A part a passing script says it did not run is shown, never hidden.
            skipped = [line.strip() for line in (done.stdout + done.stderr).splitlines() if NOT_RUN in line]
            out.append((name, PASSED, [took, *skipped]))
        elif done.returncode == 2:
            # The script's own not_run line is the reason the reports give,
            # found before the log is cut to its last lines.
            lines = (done.stdout + done.stderr).strip().splitlines()
            reason = next((line.strip() for line in reversed(lines) if NOT_RUN in line), lines[-1] if lines else "")
            out.append((name, NOT_RUN, [reason, *(line for line in lines[-15:] if line.strip() != reason)]))
        else:
            out.append((name, FAILED, (done.stdout + done.stderr).strip().splitlines()[-40:]))
    return out


def check_names(paths: list[str]) -> tuple[str, str, list[str]]:
    """No file's name or text carries a planning label."""
    name = "names carry no planning labels"
    found = []
    for path in paths:
        found += [f"{path}: planning label {label!r} in its name" for label in PLANNING_LABEL.findall(path)]
        if path in NAMING_EXEMPT:
            continue
        text = (ROOT / path).read_text(errors="ignore")
        for number, line in enumerate(text.splitlines(), 1):
            found += [f"{path}:{number}: planning label {label!r}" for label in PLANNING_LABEL.findall(line)]
    if found:
        shown = found[:10]
        if len(found) > 10:
            shown.append(f"and {len(found) - 10} more")
        shown.append("name it for what it does, cite a rule by its R- number, or state what the decision"
                     " decided (AGENTS.md, \"Names say what a thing is\")")
        return name, FAILED, shown
    return name, PASSED, []


def run_verify(components: bool = True) -> list[tuple[str, str, list[str]]]:
    """The structure checks, then each component's own check."""
    paths, rows = files(), seams()
    results = [check_cover(paths, rows), *check_doors(paths), check_names(paths)]
    if components:
        results += check_components("check")
    return results


def code_for(results: list[tuple[str, str, list[str]]]) -> int:
    states = {state for _, state, _ in results}
    return 1 if FAILED in states else 2 if NOT_RUN in states else 0


def show(results: list[tuple[str, str, list[str]]]) -> None:
    for name, state, detail in results:
        print(f"{state:<8} {name}")
        if state != PASSED or name.endswith(("/check", "/qualify")):
            for line in detail:
                print(f"         {line}")


# --- commands ---------------------------------------------------------------


def cmd_verify(_args) -> int:
    results = run_verify()
    show(results)
    code = code_for(results)
    print({0: "verify: passed", 1: "verify: FAILED", 2: "verify: not_run (a check did not run)"}[code])
    return code


def qualify_record() -> Path:
    return ROOT / ".cache" / "dev" / "qualify.json"


def note(state: str, detail: list[str]) -> str:
    """The reason a check is n/a or not_run, as the reports give it."""
    return detail[0] if detail and state in (NA, NOT_RUN) else ""


def cell(text: str) -> str:
    """Text made safe for a Markdown table cell."""
    return text.replace("|", "\\|")


def cmd_qualify(_args) -> int:
    results = run_verify() + check_components("qualify")
    show(results)
    code = code_for(results)
    clean = not git("status", "--porcelain").strip()
    if clean:
        record = qualify_record()
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps({
            "commit": git("rev-parse", "HEAD").strip(),
            # With the reason for n/a and not_run, as the report shows it.
            "results": [[name, state, note(state, detail)] for name, state, detail in results],
        }, indent=1))
    else:
        print("qualify: the working tree has uncommitted changes, so no record was kept")
    if code == 0 and all(state == NA for name, state, _ in results if name.endswith("/qualify")):
        print("qualify: not_run (no component has heavy checks yet)")
        return 2
    print({0: "qualify: passed", 1: "qualify: FAILED", 2: "qualify: not_run (a check did not run)"}[code])
    return code


def cmd_demo(args) -> int:
    return subprocess.run([str(ROOT / "demo" / "run"), *args.rest], cwd=ROOT / "demo").returncode


def pins() -> dict[str, str]:
    """The tool versions tools/versions pins: NAME=value lines."""
    path = ROOT / "tools" / "versions"
    lines = path.read_text().splitlines() if path.is_file() else []
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def cmd_doctor(_args) -> int:
    def version(command: list[str], pattern: str | None, stdin: str) -> tuple[str | None, str | None]:
        """(what the tool says its version is, None), (None, None) when it is
        not installed, or (None, what went wrong) when it could not say."""
        if not shutil.which(command[0]):
            return None, None
        try:
            done = subprocess.run(command, input=stdin, capture_output=True, text=True, timeout=120,
                                  env=dict(os.environ, GOTOOLCHAIN="local", GOENV="off"))
        except subprocess.TimeoutExpired:
            return None, f"`{' '.join(command)}` gave no answer in 120 s"
        if done.returncode != 0:
            said = (done.stdout + done.stderr).strip().splitlines()
            return None, f"`{' '.join(command)}` exited {done.returncode}" + (f": {said[-1][:100]}" if said else "")
        if pattern is None:
            return "runs", None
        found = re.search(pattern, done.stdout + done.stderr, re.M)
        return (found.group(1) if found else "an unknown version"), None

    pin = pins()
    contracts, programs = (ROOT / "contracts").is_dir(), (ROOT / "programs").is_dir()
    foundry = pin.get("FOUNDRY_VERSION")
    # name, command, the pattern that finds its version (None: it need only
    # run), needed now, pinned version, how to fix
    needs = [
        ("git", ["git", "--version"], r"^git version (\S+)", True, None, "install git"),
        ("python3", ["python3", "--version"], r"^Python (\S+)", True, None, "install Python 3"),
        ("forge", ["forge", "--version"], r"^forge Version: (\S+)", contracts, foundry, "tools/setup foundry"),
        ("anvil", ["anvil", "--version"], r"^anvil Version: (\S+)", contracts, foundry, "tools/setup foundry"),
        ("cast", ["cast", "--version"], r"^cast Version: (\S+)", contracts, foundry, "tools/setup foundry"),
        ("go", ["go", "env", "GOVERSION"], r"^go(\S+)", programs, pin.get("GO_VERSION"), "tools/setup go"),
        # gofmt has no version of its own; it comes with go, and lays out
        # a one-line file when it works.
        ("gofmt", ["gofmt"], None, programs, None, "it comes with Go: tools/setup go"),
        # Not needed by ./dev verify: contracts/slither and programs/vulncheck
        # use them, in CI and through ./dev qualify.
        ("slither", ["slither", "--version"], r"^(\d\S*)$", False, pin.get("SLITHER_VERSION"), "tools/setup slither"),
        ("govulncheck", ["govulncheck", "-version"], r"^Scanner: govulncheck@v(\S+)", False,
         pin.get("GOVULNCHECK_VERSION"), "tools/setup govulncheck"),
    ]
    bad = False
    for name, command, pattern, needed_now, pinned, fix in needs:
        found, broken = version(command, pattern, "package p\n" if name == "gofmt" else "")
        if broken:
            bad = True
            print(f"BROKEN   {name}: {broken}. {fix}")
        elif found and pinned and found != pinned:
            bad = True
            print(f"WRONG    {name}: {found}, but tools/versions pins {pinned}. {fix}")
        elif found:
            print(f"ok       {name}: {found}" + (" (pinned)" if pinned else ""))
        elif needed_now:
            bad = True
            print(f"MISSING  {name}: needed now. {fix}")
        else:
            print(f"absent   {name}: not needed by ./dev verify. {fix}")
    research = research_dir()
    print(f"ok       lp2-research: {research}" if research else
          "absent   lp2-research: optional, the project's private repository. LP2_RESEARCH names it")
    print("doctor: a fix is needed" if bad else "doctor: ok")
    return 1 if bad else 0


def changed(named_base: str) -> SimpleNamespace | None:
    """What the candidate changed since its base, read from git and SEAMS.md.
    None when no commit has that name."""
    if not git("rev-parse", "--verify", "--quiet", f"{named_base}^{{commit}}", check=False).strip():
        return None
    head = git("rev-parse", "HEAD").strip()
    base = git("merge-base", named_base, "HEAD").strip()
    dirty = bool(git("status", "--porcelain").strip())
    rows = seams()

    # What changed: committed since the base, plus anything not yet committed.
    counts: dict[str, list[int]] = {}
    for line in git("diff", "--numstat", "--no-renames", base).splitlines():
        added, removed, path = line.split("\t", 2)
        counts[path] = [0 if added == "-" else int(added), 0 if removed == "-" else int(removed)]
    status = {}
    for line in git("diff", "--name-status", "--no-renames", base).splitlines():
        letter, path = line.split("\t", 1)
        status[path] = {"A": "new", "D": "removed"}.get(letter, "changed")
    for path in git("ls-files", "-o", "--exclude-standard", "-z").split("\0"):
        if path and (ROOT / path).is_file():
            counts[path] = [len((ROOT / path).read_text(errors="ignore").splitlines()), 0]
            status[path] = "new"

    by_seam: dict[str, list[str]] = {}
    unowned = []
    for path in sorted(counts):
        seam = seam_of(path, rows)
        if seam is None:
            unowned.append(path)
        else:
            by_seam.setdefault(seam["seam"], []).append(path)
    return SimpleNamespace(
        head=head, base=base, dirty=dirty, rows=rows, counts=counts, status=status, by_seam=by_seam,
        unowned=unowned, touched=[row for row in rows if row["seam"] in by_seam],
        messages=git("log", "--format=%B%x01", f"{base}..HEAD"),
    )


def declarations(change: SimpleNamespace) -> list[str]:
    """Every function, event and error line added or removed in the declared
    interface files."""
    interface_paths = next((row["patterns"] for row in change.rows if row["seam"] == "interfaces"), [])
    declared = re.compile(r"\b(function|event|error)\s+\w+")
    delta = []
    for path in sorted(change.counts):
        if not any(path.startswith(p) for p in interface_paths):
            continue
        if change.status.get(path) == "new" and path not in git("ls-files", "--", path):
            lines = ["+" + l for l in (ROOT / path).read_text(errors="ignore").splitlines()]
        else:
            lines = git("diff", "-U0", "--no-renames", change.base, "--", path).splitlines()
        for line in lines:
            if line[:1] in "+-" and not line.startswith(("+++", "---")) and declared.search(line):
                delta.append(f"- `{line[0]} {line[1:].strip()}` ({path})")
    return delta


def door_results() -> list[tuple[str, str]]:
    out = []
    for hit in door_hits(files()):
        if hit["outside"]:
            result = f"**BROKEN**: {len(hit['outside'])} outside `{hit['allowed']}` ({', '.join(hit['outside'][:5])})"
        elif hit["inside"]:
            result = f"{hit['inside']} site(s), all inside `{hit['allowed']}`"
        else:
            result = "0 sites (nothing built behind this door yet)"
        out.append((hit["rule"], result))
    return out


def checks_not_run(change: SimpleNamespace) -> list[tuple[str, str, str]]:
    """The heavy checks and the demo reconciliation: check, status, where it
    runs. A heavy check has a result only from a ./dev qualify of this commit."""
    record = qualify_record()
    kept = json.loads(record.read_text()) if record.is_file() else {}
    out = []
    if kept.get("commit") == change.head and not change.dirty:
        for name, state, *why in kept["results"]:
            if name.endswith("/qualify"):
                reason = f": {cell(why[0])}" if why and why[0] else ""
                out.append((name, f"`{state}` on this commit{reason}", "`./dev qualify`"))
    else:
        for folder in QUALIFY_DIRS:
            out.append((f"{folder}/qualify (heavy checks)", "`not_run`", "`./dev qualify`, when the stage closes"))
        for folder, reason in NO_QUALIFY.items():
            if (ROOT / folder).is_dir():
                out.append((f"{folder}/qualify", f"`n/a`: {reason}", ""))
    out.append(("Demo reconciled against the calculator", "`not_run` by this report",
                "`./dev demo`, at landing when behaviour changed, and at stage close"))
    return out


def cmd_review(args) -> int:
    change = changed(args.base)
    if change is None:
        print(f"review: no commit named {args.base}", file=sys.stderr)
        return 64
    head, base, dirty, rows, counts, status = (change.head, change.base, change.dirty, change.rows,
                                               change.counts, change.status)
    by_seam, unowned, touched, messages = change.by_seam, change.unowned, change.touched, change.messages
    base_rows = seams_at(base)

    rules = sorted(set(re.findall(r"\b[RD]-\d{2}\b", messages)))
    specs = sorted(set(re.findall(r"^Spec:\s*(.+)$", messages, re.M)))
    asks = re.findall(r"^Needs-owner:\s*(.+)$", messages, re.M)
    rulings = sorted(set(re.findall(r"D-\d{2}", " ".join(re.findall(r"^Council:\s*(.+)$", messages, re.M)))))

    frozen = [row["seam"] for row in touched if row["freeze"] == "yes"]
    owned = [row["seam"] for row in touched if row["review"] == "owner"]
    # Nothing here waits for the owner. An owner-routed seam is reported to
    # the owner, who reads it afterwards. A council-routed seam proceeds only
    # when the commits name a council ruling whose record exists.
    council = [row["seam"] for row in touched if row["review"] == "council"]
    # The council's records are kept in the project's private repository.
    # Without it on this machine, a named ruling is unchecked, not missing.
    research = research_dir()
    missing = [d for d in rulings if not (research and (research / "council" / f"{d}.md").is_file())]
    ruled = bool(council and rulings and not missing)
    unchecked = bool(council and rulings and not research)
    unruled = ""
    if unchecked:
        unruled = f"the record of {', '.join(rulings)} is not on this machine"
    elif council and not ruled:
        unruled = (f"no council record found for {', '.join(missing)}" if rulings
                   else "no council ruling named by the commits")
    needs_owner = [row for row in touched if row["review"] == "owner" or (row["review"] == "council" and not ruled)]
    other = [row["seam"] for row in touched if row["freeze"] == "no" and row["seam"] != "factory"]
    # Route by the map as it was at the base too, so a change that edits
    # SEAMS.md cannot move itself out of the owner's view.
    base_touched = {seam_of(p, base_rows)["seam"] for p in counts if seam_of(p, base_rows)}
    for row in base_rows:
        if row["seam"] in base_touched and row["review"] == "owner" and row["seam"] not in owned:
            owned.append(f"{row['seam']} (owner-routed at the base)")
        if row["seam"] in base_touched and row["freeze"] == "yes" and row["seam"] not in frozen:
            frozen.append(f"{row['seam']} (a freeze seam at the base)")

    out = print
    out("# Change report")
    out()
    out(f"> `./dev review --base {args.base}` · candidate `{head[:10]}`"
        + (" **plus uncommitted changes**" if dirty else "") + f" · base `{base[:10]}`")
    out(f"> re-run: check out `{head[:10]}` and run `./dev review --base {base[:10]}`")
    out()
    if not counts:
        out("Nothing has changed since the base.")
        return 0

    out("## Classification")
    out()
    if frozen:
        if ruled and set(frozen) <= set(council):
            who = f"Decided by council ruling {', '.join(rulings)}. The owner keeps or changes it later."
        elif unchecked:
            who = f"It names council ruling {', '.join(rulings)}, which is checked before it lands."
        elif unruled:
            who = "It needs a council ruling before it lands."
        else:
            who = "It follows its approved spec. The owner reads it afterwards and keeps or changes it."
        out(f"**Freeze change.** It alters what is being built: {', '.join(frozen)}. {who}")
        if other and set(frozen) == {"simulation formats"}:
            # This seam's own rule (simulator/formats/README.md): a format
            # lands with the reader and the code that acts on it.
            out(f"It also changes {', '.join(other)}. A format change lands with the reader"
                " and the code that acts on it, in one change.")
        elif other:
            out(f"It also changes {', '.join(other)}. A freeze and the code that implements it should be separate changes.")
    else:
        out("**Implements the frozen rules.** No rule, shared example or contract interface changed.")
    out(f"Rules and decisions named by the commits: {', '.join(rules) if rules else 'none'}."
        + (f" Spec: {'; '.join(specs)}." if specs else ""))
    reasons = owned + (["a file no seam owns"] if unowned else []) + (["a decision named by the commits"] if asks else [])
    told = f" It is also reported to the owner ({', '.join(reasons)})." if reasons else ""
    if unruled:
        verdict = "COUNCIL RULING NOT CHECKED" if unchecked else "COUNCIL RULING NEEDED"
        out(f"**Routing: {verdict}** ({', '.join(council)}: {unruled}).{told}")
        if not research:
            out("The council's records are kept in the project's private repository, where a rule change"
                " is checked against its ruling before it lands."
                + ("" if rulings else " One that names none is ruled on there: its pull request says what"
                   " the rule should be and why, citing the litepaper page."))
    elif reasons:
        out(f"**Routing: agent review, then reported to the owner** ({', '.join(reasons)})."
            " It does not wait for the owner, who reads it afterwards.")
    if reasons:
        out(f"**Checkpoint: `{base[:10]}`**, the last commit before this change. To take another direction,"
            f" revert `{base[:10]}..{head[:10]}` and build again from there.")
    elif ruled:
        out(f"**Routing: council ruling {', '.join(rulings)}, then agent review.** The owner is not waited for,"
            " and keeps or changes the ruling later.")
    elif not unruled:
        out("**Routing: agent review only.** No owner-routed seam was touched and no decision was named.")
    out()

    out("## Structure")
    out()
    out("| Seam | What crosses it | Files | Lines | Review |")
    out("|---|---|---|---|---|")
    for row in touched:
        paths = by_seam[row["seam"]]
        added = sum(counts[p][0] for p in paths)
        removed = sum(counts[p][1] for p in paths)
        out(f"| {row['seam']} | {row['what crosses it']} | {len(paths)} | +{added} / -{removed} | {row['review']} |")
    out()
    for row in touched:
        if row["review"] == "agent":
            continue
        out(f"**{row['seam']}**")
        for path in by_seam[row["seam"]][:20]:
            out(f"- `{path}` ({status.get(path, 'changed')}, +{counts[path][0]} / -{counts[path][1]})")
        if len(by_seam[row["seam"]]) > 20:
            out(f"- and {len(by_seam[row['seam']]) - 20} more")
        out()
    if unowned:
        out("**Files no seam owns** (unresolved, so this widens the review):")
        for path in unowned[:20]:
            out(f"- `{path}`")
        out()

    out("## Contract surface")
    out()
    delta = declarations(change)
    if delta:
        out("Declarations added (+) or removed (-) in the declared interface files:")
        for line in delta:
            out(line)
    elif (ROOT / "contracts").is_dir():
        out("No declaration line changed in the declared interface files.")
    else:
        out("No contracts exist yet.")
    out()
    out("This reads the interface files only. A public function added straight to an"
        " implementation contract does not show here; `contracts/check` catches it by"
        " comparing each contract's compiled ABI with its interface file.")
    out()

    out("## Doors")
    out()
    out("| Rule | Result |")
    out("|---|---|")
    for rule, result in door_results():
        out(f"| {rule} | {result} |")
    out()

    out("## Checks run on this candidate")
    out()
    results = run_verify(components=args.checks)
    if not args.checks:
        results += [(f"{folder}/check", NOT_RUN, ["not asked for: `./dev review --checks` or `./dev verify`"])
                    for folder in CODE_DIRS if (ROOT / folder).is_dir()]
    out("| Check | Result |")
    out("|---|---|")
    for name, state, detail in results:
        why = note(state, detail)
        out(f"| {name} | {state}{f' ({cell(why)})' if why else ''} |")
    if code_for(results) == 1:
        out()
        out("**A structure check failed.** Run `./dev verify` for the output.")
    out()

    out("## Checks not run")
    out()
    out("| Check | Status | Where it runs |")
    out("|---|---|---|")
    for name, state, where in checks_not_run(change):
        out(f"| {name} | {state} | {where} |".replace("|  |", "| |"))
    out()

    out("## For you to read")
    out()
    items = [f"{ask}" for ask in asks]
    for row in needs_owner:
        items.append(f"The change to **{row['seam']}** ({row['what crosses it']}): {len(by_seam[row['seam']])} file(s), listed under Structure."
                     + (f" It waits on the council, not on you ({unruled})." if row["review"] == "council" else ""))
    if needs_owner and not asks:
        items.append("The commits do not say what this changes for a participant. Before this lands,"
                     " the builder adds a `Needs-owner:` line that says so in one sentence, and the reviewer checks it.")
    if unowned:
        items.append("Files no seam owns: the builder gives them a row in `SEAMS.md` or moves them.")
    if items:
        for number, item in enumerate(items, 1):
            out(f"{number}. {item}")
    elif ruled:
        out("Nothing now.")
    else:
        out("Nothing. No owner-routed seam changed and no decision was left open.")
    if ruled:
        out()
        out(f"Not waiting for you: council ruling {', '.join(rulings)} decided the change to {', '.join(council)}."
            f" The record{'s are' if len(rulings) > 1 else ' is'} in `lp2-research/council/`, yours to keep or change later.")
    out()
    out("This report shows what changed and what ran. It does not say the change is right.")
    return 0


# --- the change summary -----------------------------------------------------

WRITTEN_SECTIONS = ("What this changes", "Verified", "Design choices and assumptions", "Agent team")
LISTED = re.compile(r"^(\||[-*] |\d+\. )")
NUMBERED = re.compile(r"^(\d+)\.\s+(.*)$")


def headline(body: list[str]) -> tuple[str, list[str]]:
    """A section's first line when it is a plain sentence, and the rest. The
    sentence is what the table at the top of the summary shows."""
    for at, line in enumerate(body):
        if line.strip():
            if LISTED.match(line.strip()):
                return "", body
            return line.strip(), body[at + 1:]
    return "", body


def written(path: Path) -> dict | str:
    """The written half of a summary: a title, a lead and the named sections.
    Returns the reason as a string when the file cannot be used."""
    if not path.is_file():
        return f"no file at {path}"
    lines = path.read_text().splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines or not lines[0].startswith("# "):
        return f"{path.name} must start with its title, as a line beginning '# '"
    parts: dict = {"title": lines[0][2:].strip(), "lead": [], "sections": {}}
    into = parts["lead"]
    for line in lines[1:]:
        if line.startswith("## "):
            name = line[3:].strip()
            if name not in WRITTEN_SECTIONS:
                return f"{path.name}: no section is called '{name}'. The sections are: {'; '.join(WRITTEN_SECTIONS)}"
            if name in parts["sections"]:
                return f"{path.name}: the section '{name}' appears twice"
            into = parts["sections"][name] = []
        else:
            into.append(line.rstrip())
    return parts


def trimmed(lines: list[str]) -> list[str]:
    text = "\n".join(lines).strip("\n")
    return text.split("\n") if text.strip() else []


def fold(title: str, body: list[str]) -> list[str]:
    """A section the reader opens with a click. The blank lines are what let
    the Markdown inside it render."""
    return ["<details>", f"<summary>{title}</summary>", "", *trimmed(body), "", "</details>", ""]


def cmd_summary(args) -> int:
    change = changed(args.base)
    if change is None:
        print(f"summary: no commit named {args.base}", file=sys.stderr)
        return 64
    text = None
    if args.written:
        text = written(Path(args.written))
        if isinstance(text, str):
            print(f"summary: {text}", file=sys.stderr)
            return 64
    sections = text["sections"] if text else {}
    team, more = headline(sections.get("Agent team", []))
    if trimmed(more) or ("Agent team" in sections and not team):
        print("summary: Agent team is one line: how many agents took part in the change, the models they"
              " ran on, and what review found and had fixed before it landed", file=sys.stderr)
        return 64
    head, base, counts, by_seam = change.head, change.base, change.counts, change.by_seam

    out = print
    out(f"## {text['title'] if text else git('log', '-1', '--format=%s').strip()}")
    out()
    named = sorted(set(re.findall(r"\b[RD]-\d{2}\b", change.messages)))
    rules, decisions = [n for n in named if n[0] == "R"], [n for n in named if n[0] == "D"]
    out(f"`{head[:7]}`" + (" **plus uncommitted changes**" if change.dirty else "") + f" on `{base[:7]}`"
        + (f" · rules {', '.join(rules)}" if rules else "")
        + (f" · decisions {', '.join(decisions)}" if decisions else ""))
    out()
    if not counts:
        out("Nothing has changed since the base.")
        return 0
    lead = trimmed(text["lead"]) if text else []
    if lead:
        out(f"**{' '.join(line.strip() for line in lead if line.strip())}**")
        out()

    # A seam is sensitive when the map routes it to the owner, here or at the
    # base, so a change that edits SEAMS.md cannot unmark itself.
    base_rows = seams_at(base)

    def at_base(path: str, key: str, value: str) -> bool:
        row = seam_of(path, base_rows)
        return bool(row) and row[key] == value

    sensitive = {row["seam"] for row in change.touched
                 if row["review"] == "owner" or any(at_base(p, "review", "owner") for p in by_seam[row["seam"]])}
    frozen = [row for row in change.touched
              if row["freeze"] == "yes" or any(at_base(p, "freeze", "yes") for p in by_seam[row["seam"]])]
    added = sum(n[0] for n in counts.values())
    removed = sum(n[1] for n in counts.values())
    touches = [f"**{row['seam']} (sensitive)**" if row["seam"] in sensitive else row["seam"] for row in change.touched]
    if change.unowned:
        touches.append(f"**{len(change.unowned)} file(s) no seam owns**")
    touches.append(f"{len(counts)} file{'s' if len(counts) != 1 else ''}, +{added} −{removed}")

    delta = declarations(change)
    if frozen:
        said = []
        for row in frozen:
            count = len(by_seam[row["seam"]])
            item = f"{row['seam']} ({count} file{'s' if count != 1 else ''}"
            if row["seam"] == "interfaces" and delta:
                plus = sum(1 for line in delta if line.startswith("- `+"))
                item += f", +{plus} −{len(delta) - plus} declarations"
            said.append(item + ")")
        surface = "**Changed**: " + " · ".join(said)
    else:
        surface = "Unchanged"

    results = run_verify(components=args.checks)
    code = code_for(results)
    kind = "fast" if args.checks else "structure"
    if code == 1:
        ran = f"**{kind} checks failed**"
    elif code == 2:
        ran = f"{kind} checks incomplete: {sum(1 for _, state, _ in results if state == NOT_RUN)} not run"
    else:
        ran = f"{kind} checks pass"
    heavy = checks_not_run(change)
    passed = sum(1 for _, state, _ in heavy if f"`{PASSED}`" in state)
    failed = sum(1 for _, state, _ in heavy if f"`{FAILED}`" in state)
    skipped = [name.split("/")[0] for name, state, _ in heavy if f"`{NOT_RUN}`" in state and "/qualify" in name]
    not_run = [] if args.checks else ["component checks"]
    not_run += [name.replace("/", " ") for name, state, _ in results if state == NOT_RUN]
    if skipped:
        not_run.append(f"heavy checks ({', '.join(skipped)})")
    not_run += [name[0].lower() + name[1:] for name, state, _ in heavy
                if f"`{NOT_RUN}`" in state and "/qualify" not in name]
    missed = " · ".join(not_run)

    claims, proof = headline(sections.get("Verified", []))
    claim_rows = [line for line in proof if line.strip().startswith("|")]
    verified = ([f"{len(claim_rows) - 2} claim{'s' if len(claim_rows) != 3 else ''}"] if len(claim_rows) > 2 else []) + [ran]
    if passed:
        verified.append(f"{passed} heavy check{'s' if passed != 1 else ''} pass")
    if failed:
        verified.append(f"**{failed} heavy check{'s' if failed != 1 else ''} failed**")
    if claims:
        verified.append(claims)

    out("| | |")
    out("|---|---|")
    out(f"| **Touches** | {' · '.join(touches)} |")
    out(f"| **Interfaces and rules** | {surface} |")
    out(f"| **Verified** | {cell(' · '.join(verified))} |")
    out(f"| **Not run** | {cell(missed[0].upper() + missed[1:]) if missed else 'Nothing'} |")
    out(f"| **Agent team** | {cell(team) if team else 'Not recorded here'} |")
    out()

    out("### Design choices and assumptions")
    out()
    choices = trimmed(sections.get("Design choices and assumptions", []))
    items: list[tuple[str, str, list[str]]] = []
    opening = []
    for line in choices:
        start = NUMBERED.match(line)
        if start:
            items.append((start.group(1), start.group(2), []))
        elif items:
            items[-1][2].append(line.strip())
        else:
            opening.append(line)
    if "Design choices and assumptions" not in sections:
        out("*Not written for this change.*")
    for line in trimmed(opening):
        out(line)
    if opening and items:
        out()
    for number, line, _ in items:
        out(f"{number}. {line}")
    out()

    def folded(title: str, body: list[str]) -> None:
        for line in fold(title, body):
            out(line)

    what = trimmed(sections.get("What this changes", []))
    if what:
        folded("What this changes", what)

    body = ["| Seam | What crosses it | Files | Lines | Sensitive seam |", "|---|---|---|---|---|"]
    for row in change.touched:
        paths = by_seam[row["seam"]]
        body.append(f"| {row['seam']} | {row['what crosses it']} | {len(paths)} |"
                    f" +{sum(counts[p][0] for p in paths)} −{sum(counts[p][1] for p in paths)} |"
                    f" {'**yes**' if row['seam'] in sensitive else 'no'} |")
    body.append("")
    for row in change.touched:
        if row["seam"] not in sensitive:
            continue
        body.append(f"**{row['seam']}**")
        body += [f"- `{path}` ({change.status.get(path, 'changed')}, +{counts[path][0]} −{counts[path][1]})"
                 for path in by_seam[row["seam"]][:20]]
        if len(by_seam[row["seam"]]) > 20:
            body.append(f"- and {len(by_seam[row['seam']]) - 20} more")
        body.append("")
    if change.unowned:
        body.append("**Files no seam owns**")
        body += [f"- `{path}`" for path in change.unowned[:20]]
        body.append("")
    if delta:
        body.append("**Interfaces.** Declarations added (+) or removed (−) in the declared interface files:")
        body += delta
    elif (ROOT / "contracts").is_dir():
        body.append("**Interfaces.** No declaration line changed in the declared interface files.")
    body.append("")
    body.append("**Doors.** A door rule says a kind of action may appear in one place only.")
    body.append("")
    body += ["| Rule | Result |", "|---|---|"] + [f"| {rule} | {result} |" for rule, result in door_results()]
    folded("Seams and doors", body)

    count = len(claim_rows) - 2
    body = trimmed(proof) + [""] if trimmed(proof) else []
    body.append("Checks this summary ran" + ("" if args.checks else " (the structure checks only)") + ":")
    body.append("")
    body += ["| Check | Result |", "|---|---|"]
    for name, state, detail in results:
        why = note(state, detail)
        body.append(f"| {name} | {state}{f' ({cell(why)})' if why else ''} |")
    folded(f"Verified: the {count} claim{'s' if count != 1 else ''} and their evidence" if count > 0
           else "Verified: the checks that ran", body)

    body = ["| Check | Status | When it runs |", "|---|---|---|"]
    if not args.checks:
        body.append("| Each component's own check (build and tests) | `not_run` by this summary |"
                    " `./dev verify`, on every change |")
    body += [f"| {name} | {state.replace('this report', 'this summary')} | {where} |".replace("|  |", "| |")
             for name, state, where in heavy]
    folded("Checks not run, and when they run", body)

    if any(detail for _, _, detail in items):
        body = []
        for number, line, detail in items:
            body.append(f"{number}. **{line}**")
            if trimmed(detail):
                body += ["", *(f"   {more}" if more else "" for more in trimmed(detail)), ""]
        folded("Design choices and assumptions: detail on each", body)

    out(f"*Shows what changed, what was checked and what was not. It does not say the change is right."
        f" The table and the seam, door and check sections are generated: `./dev summary --base {base[:7]}`"
        f" at `{head[:7]}`.*")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="./dev", description="The one front door. Commands: AGENTS.md")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="what this machine has and lacks").set_defaults(run=cmd_doctor)
    commands.add_parser("verify", help="the fast checks, every change").set_defaults(run=cmd_verify)
    review = commands.add_parser("review", help="the change report a reviewer reads")
    review.add_argument("--base", default="main")
    review.add_argument("--checks", action="store_true", help="also run each component's check (build and tests)")
    review.set_defaults(run=cmd_review)
    summary = commands.add_parser("summary", help="the one-screen summary of a change")
    summary.add_argument("--base", default="main")
    summary.add_argument("--checks", action="store_true", help="also run each component's check (build and tests)")
    summary.add_argument("--written", metavar="FILE", help="the written half: title, lead and the named sections")
    summary.set_defaults(run=cmd_summary)
    commands.add_parser("qualify", help="the heavy checks, when a stage closes").set_defaults(run=cmd_qualify)
    demo = commands.add_parser("demo", help="the one-command demo")
    demo.add_argument("rest", nargs=argparse.REMAINDER)
    demo.set_defaults(run=cmd_demo)
    try:
        args = parser.parse_args()
    except SystemExit as stop:
        return 64 if stop.code not in (0, None) else 0
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
