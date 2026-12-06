"""A study's notes, each written once, and the standing computed from them
(formats/README.md, "Notes" and "Standing").

`write` makes one note about a scorecard's digest, numbered one above the
highest. It holds an exclusive lock on the notes folder while it reads the
notes afresh, takes the number and creates the file, so two writers never
take one number. The folder's own reader reads the note before it is
placed, so a note written is one the reader takes, and it is created
exclusively, so a note file that exists is never rewritten (NOTE_EXISTS). `standing` gives the
highest standing that holds and the facts beside it; `listed` gives every
note as the file holds it. Notes are read by folder.py and nothing else.
"""
from __future__ import annotations

import datetime
import fcntl
import os
import tempfile
from pathlib import Path

import folder  # puts simulator/ on the path
import scenario_text  # noqa: E402
import scorecard

NOTE_EXISTS = "NOTE_EXISTS"
NOT_RUN, DRAFT = scorecard.NOT_RUN, scorecard.DRAFT
REPRODUCED, REVIEWED, ACCEPTED = "reproduced", "reviewed", "accepted"


def family(model: str) -> str:
    """A model's family: the text of model before /, as written; a person's is person."""
    return model.split("/", 1)[0]


def newest(notes, kind: str) -> folder.Note | None:
    return max((x for x in notes if x.kind == kind), key=lambda x: x.n, default=None)


def write(study: folder.Study, kind: str, by: str, model: str, about: str, fields: dict) -> folder.Note:
    """Write one note about the digest about, numbered one above the highest
    note in the folder as it is read under the notes folder's lock, so a
    writer whose reading of the study is older takes the next number. A
    review names the newest finding about its digest (the tool writes it),
    else NO_FINDING. A note the reader would not take is NOTE_UNREADABLE and
    is not written; a file of its name that exists is NOTE_EXISTS and is left
    as it is."""
    folder.who({"by": by, "model": model}, "the note", folder.NOTE_UNREADABLE)
    where = study.folder / folder.NOTES
    where.mkdir(exist_ok=True)
    lock = os.open(where, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)  # released when closed
        now = folder.notes(study.folder)
        n = max((x.n for x in now), default=0) + 1
        if kind == "review":
            finding = newest((x for x in now if x.about == about), "finding")
            if finding is None:
                raise folder.Refused(folder.NO_FINDING, f"no finding about {about} to review")
            fields = {"verdict": fields["verdict"], "finding": finding.n, "text": fields["text"]}
        doc = {"kind": kind, "by": by, "model": model, "written": datetime.date.today().isoformat(), "about": about,
               **fields}
        name = f"{n}-{kind}-{folder.slug(by)}.toml"
        text = toml(doc)
        with tempfile.TemporaryDirectory(prefix="note-") as scratch:  # the reader reads it before it is placed
            (Path(scratch) / name).write_text(text, encoding="utf-8")
            read = folder.note(Path(scratch) / name)
        try:
            with open(where / name, "x", encoding="utf-8") as out:
                out.write(text)
        except FileExistsError:
            raise folder.Refused(NOTE_EXISTS, f"{folder.NOTES}/{name} exists, and a note file is written once") \
                from None
        return read
    finally:
        os.close(lock)


def toml(doc: dict) -> str:
    """A note's keys as TOML, in doc's order: strings as the scenario text
    quotes them, differed as a list of inline tables."""
    lines = []
    for key, value in doc.items():
        if isinstance(value, bool):
            shown = "true" if value else "false"
        elif isinstance(value, int):
            shown = str(value)
        elif isinstance(value, str):
            shown = scenario_text.quoted(value)
        else:  # differed
            shown = "[" + "".join("\n  { " + ", ".join(f"{k} = {scenario_text.quoted(v)}" for k, v in item.items())
                                  + " }," for item in value) + ("\n]" if value else "]")
        lines.append(f"{key} = {shown}")
    return "\n".join(lines) + "\n"


def standing(study: folder.Study, card: dict | None) -> tuple[str, dict | None]:
    """The highest standing that holds, and the facts beside it (None when
    not run). Only notes about the current scorecard's digest count. A
    scorecard whose cells ran under a candidate marks it: "reviewed, under
    candidate buy-and-bond"."""
    if card is None:
        return NOT_RUN, None
    now = [x for x in study.notes if x.about == card["digest"]]
    rerun, finding, acceptance = newest(now, "rerun"), newest(now, "finding"), newest(now, "acceptance")
    reproduced = rerun is not None and rerun.fields["same"]
    reviews = [x for x in now if x.kind == "review" and finding is not None and x.fields["finding"] == finding.n
               and x.by != study.by and family(x.model) != family(study.model)]
    reviewed = reproduced and bool(reviews)
    held = ACCEPTED if acceptance else REVIEWED if reviewed else REPRODUCED if reproduced else DRAFT
    held += "".join(f", under candidate {x['name']}" for x in scorecard.candidates(card) or [])
    facts = scorecard.facts(study, card) | {
        "rerun": None if rerun is None else {
            "note": rerun.n, "by": rerun.by, "model": rerun.model, "commit": rerun.fields["commit"],
            "same": rerun.fields["same"], "author": rerun.by == study.by},
        "finding": None if finding is None else finding.n,
        "reviews": [{"note": x.n, "by": x.by, "model": x.model, "verdict": x.fields["verdict"]} for x in reviews],
        "challenges": sum(x.kind == "challenge" for x in now),
        "acceptance": None if acceptance is None else {
            "note": acceptance.n, "by": acceptance.by, "model": acceptance.model,
            "skipped": [s for s, ok in ((REPRODUCED, reproduced), (REVIEWED, reviewed)) if not ok]}}
    return held, facts


def listed(study: folder.Study, card: dict | None) -> list[dict]:
    """Every note as its file holds it, with its number, its file and
    whether it is about the current scorecard's digest."""
    return [{"n": x.n, "file": f"{folder.NOTES}/{x.file}", "kind": x.kind, "by": x.by, "model": x.model,
             "written": x.written, "about": x.about, **x.fields,
             "current": card is not None and x.about == card["digest"]} for x in study.notes]
