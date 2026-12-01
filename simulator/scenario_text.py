"""A scenario file as a person changes it: what it says, its values as the
fields of a form, and a rewrite of its text that changes only the values a
person set.

Standard library only. What a file means stays the scenario reader's
(scenario.py): this module reads the file's TOML only to list the values it
holds as written, and every text it makes is read by the reader before it is
written anywhere (simulator/edit).
"""
from __future__ import annotations

import copy
import re
import tomllib

import scenario

SENTENCE = re.compile(r"^(.*?[.?])(?= |$)")
# An entry of these lists of tables is a participant, named by its `name`.
PARTICIPANTS = {"orchestrators": "node", "apps": "app", "delegators": "delegator", "traders": "trader"}
MOST_MEMBERS = 10_000  # the most members of a counted entry whose names a refusal is matched against


def says(text: str) -> str | None:
    """The first sentence of the comment lines the file starts with."""
    lines = []
    for line in text.splitlines():
        line = line.strip()  # TOML lets a comment be indented, and a file start with blank lines
        if not line.startswith("#"):
            if line or lines:
                break
            continue
        lines.append(line[1:])
    comment = " ".join(" ".join(lines).split())
    if not comment:
        return None
    first = SENTENCE.match(comment)
    return first.group(1) if first else comment


def described(file: str, text: str, read) -> dict:
    """One line of simulator/describe: the file as read() reads it with the
    scenario reader, and its form."""
    out = {"file": file, "name": None, "says": says(text),
           "apps": None, "orchestrators": None, "delegators": None, "rounds": None, "refused": None, "form": None}
    try:
        s = read()
    except scenario.ScenarioError as error:
        out["refused"] = {"code": error.code, "name": error.name, "detail": error.detail}
    else:
        out.update(name=s.name, apps=len(s.apps), orchestrators=len(s.orchestrators),
                   delegators=len(s.delegators), rounds=s.rounds)
    out["form"] = form(text, out["refused"])
    return out


# --- the form ---------------------------------------------------------------------------


def form(text: str, refused: dict | None) -> list[dict] | None:
    """The file's values as written, one entry per participant or table:
    {"title", "refused", "fields": [{"path", "label", "text"}]}. `path` is
    the value's place in the file, `text` what a form shows of it. An entry
    the reader's refusal names carries that refusal. None when the file is
    not TOML at all."""
    try:
        doc = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return None
    top = {"title": "the scenario", "names": ["the file"], "fields": []}
    entries = [top]
    for key, value in doc.items():
        if key == "capabilities" and isinstance(value, dict):
            for capability, spec in value.items():
                entries.append(entry(f"capability {capability}", [capability], ["capabilities", capability], spec))
        elif isinstance(value, dict):
            entries.append(entry(f"[{key}]", [f"[{key}]"], [key], value))
        elif isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            for i, item in enumerate(value):
                title, names = participant(key, i, item)
                entries.append(entry(title, names, [key, i], item))
        else:
            leaves(top["fields"], [key], value, [key])
    for e in entries:
        names = e.pop("names")
        e["refused"] = refused if refused and refused["name"] in names else None
    return [{"title": e["title"], "refused": e["refused"], "fields": e["fields"]} for e in entries]


def entry(title: str, names: list[str], path: list, value) -> dict:
    fields: list[dict] = []
    leaves(fields, path, value, [])
    return {"title": title, "names": names, "fields": fields}


def participant(key: str, i: int, item: dict) -> tuple[str, list[str]]:
    """An entry's title, and the names the reader may give it in a refusal."""
    name = item.get("name")
    if key == "announcements":
        return f"announcement, round {item.get('round')}", [f"the announcement of round {item.get('round')}"]
    if key == "faults":
        where = f"the fault of {item.get('node') or item.get('service')}" if isinstance(item.get("service"), str) \
            else "a fault"
        return where, [where]
    if not isinstance(name, str):
        return f"{key} {i + 1}", ["an entry"]
    names = [name]
    count = item.get("count")
    if isinstance(count, int) and not isinstance(count, bool) and 0 < count <= MOST_MEMBERS:
        names += scenario.numbered(name, count)
    return f"{PARTICIPANTS.get(key, key)} {name}", names


def leaves(fields: list[dict], path: list, value, label: list[str]) -> None:
    """Each value under path a form can show, as a field."""
    if isinstance(value, dict):
        for k, v in value.items():
            leaves(fields, [*path, k], v, [*label, k])
    elif isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
        for i, item in enumerate(value):
            tag = item.get("capability") or item.get("name") or (f"round {item['round']}" if "round" in item else None)
            leaves(fields, [*path, i], item, [*label, str(tag) if tag is not None else str(i + 1)])
    else:
        shown = literal(value, plain=True)
        if shown is not None:
            fields.append({"path": path, "label": " · ".join(label), "text": shown})


def literal(value, plain: bool = False) -> str | None:
    """A value as TOML writes it, or, with plain, as a form shows it (a
    string unquoted); None for a value a form does not show."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value if plain else quoted(value)
    if isinstance(value, list) and all(isinstance(x, (int, str)) and not isinstance(x, bool) for x in value):
        return "[" + ", ".join(literal(x) for x in value) + "]"
    return None


def quoted(s: str) -> str:
    """s as a TOML basic string."""
    out = []
    for ch in s:
        if ch in '"\\':
            out.append("\\" + ch)
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


# --- the rewrite ------------------------------------------------------------------------


class Unplaced(Exception):
    """A value set that is not in the file, or whose place in its text
    cannot be found."""


def typed(old, text: str):
    """What a person typed into a field, as the kind of value it replaces: a
    whole number may carry , or _ between its digits, and a list is written
    as TOML writes it. Text that is not that kind is written as a string, and
    the scenario reader refuses it with its own code."""
    if isinstance(old, int) and not isinstance(old, bool):
        digits = re.sub(r"[,_\s]", "", text)
        if re.fullmatch(r"[+-]?[0-9]+", digits):
            return int(digits)
    if isinstance(old, list):
        try:
            doc = tomllib.loads("v = " + text)
        except (tomllib.TOMLDecodeError, ValueError):
            return text
        if list(doc) == ["v"] and literal(doc["v"]) is not None:
            return doc["v"]
    return text


def rewrite(text: str, sets: list[tuple[list, str]]) -> str:
    """text with each value at a path set to what was typed, every other
    character as it was. Each change is found by trying each place the
    value's key is written and keeping the one whose text reads as the file
    with that value, and only that value, changed."""
    doc = tomllib.loads(text)
    for path, typed_text in sets:
        old = at(doc, path)
        value = typed(old, typed_text)
        if value == old and type(value) is type(old):
            continue
        expected = copy.deepcopy(doc)
        walk(expected, path[:-1])[path[-1]] = value
        text = placed(text, path, old, value, expected)
        doc = expected
    return text


def at(doc, path: list):
    """The value at path, one a form changes, or Unplaced."""
    value = walk(doc, path)
    if not path or not isinstance(path[-1], str) or literal(value) is None:
        raise Unplaced(f"{' · '.join(map(str, path))} is not a value the form changes")
    return value


def walk(doc, path: list):
    value = doc
    for step in path:
        if isinstance(value, dict) and isinstance(step, str) and step in value:
            value = value[step]
        elif isinstance(value, list) and isinstance(step, int) and not isinstance(step, bool) and 0 <= step < len(value):
            value = value[step]
        else:
            raise Unplaced(f"{' · '.join(map(str, path))} is not in the file")
    return value


def placed(text: str, path: list, old, value, expected: dict) -> str:
    key = re.escape(path[-1])
    for m in re.finditer(rf"(?<![\w-])(?:{key}|\"{key}\"|'{key}')[ \t]*=[ \t]*", text):
        end = value_end(text, m.end())
        if end is None or reads(text[m.end():end]) != old:  # a quick look first: only a place holding old can be it
            continue
        candidate = text[:m.end()] + literal(value) + text[end:]
        try:
            if tomllib.loads(candidate) == expected:
                return candidate
        except (tomllib.TOMLDecodeError, ValueError):
            continue
    raise Unplaced(f"{' · '.join(map(str, path))} could not be found in the file's text")


def reads(written: str):
    """The value a TOML value's text reads as, or None."""
    try:
        return tomllib.loads("v = " + written)["v"]
    except (tomllib.TOMLDecodeError, ValueError):
        return None


def value_end(text: str, i: int) -> int | None:
    """Where the value written at text[i] ends, or None for one a form does
    not change in place (a multi-line string, an inline table)."""
    if i >= len(text):
        return None
    c = text[i]
    if c in "\"'":
        if text.startswith(c * 3, i):
            return None
        j = i + 1
        while j < len(text) and text[j] != "\n":
            if c == '"' and text[j] == "\\":
                j += 2
                continue
            if text[j] == c:
                return j + 1
            j += 1
        return None
    if c == "[":
        depth, j = 0, i
        while j < len(text):
            c = text[j]
            if c in "\"'":
                end = value_end(text, j)
                if end is None:
                    return None
                j = end
                continue
            if c == "#":
                j = text.find("\n", j)
                if j < 0:
                    return None
                continue
            depth += {"[": 1, "]": -1}.get(c, 0)
            if depth == 0:
                return j + 1
            j += 1
        return None
    m = re.compile(r"[^\s,\]}#\[{]+").match(text, i)
    return m.end() if m else None
