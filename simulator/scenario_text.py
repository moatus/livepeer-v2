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
import functools
import math
import re
import tomllib

import scenario
import strategies

SENTENCE = re.compile(r"^(.*?[.?])(?= |$)")
# An entry of these lists of tables is a participant, named by its `name`.
PARTICIPANTS = {"orchestrators": "node", "apps": "app", "delegators": "delegator", "traders": "trader"}
IDENTIFIED_BY = ("name", "capability", "round")  # the keys a path names an item of a list of tables by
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
    {"title", "refused", "fields": [{"path", "label", "words", "text"}]}.
    `path` is the value's place in the file, `label` its keys as the file
    writes them, `words` what it is in words with its unit (words()), and
    `text` what a form shows of it. A delegator entry also has a field for
    each option its strategy takes (strategies.STRATEGIES) that the file
    does not write and that has a default, showing the default (offered()).
    An entry the reader's refusal names carries that refusal. None when the
    file is not TOML at all."""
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
                tasks = key == "apps" and item.get("via") == scenario.GATEWAY  # its demand counts tasks
                entries.append(entry(title, names, [key, selector(value, i)], item, tasks))
                if key == "delegators":
                    entries[-1]["fields"] += [
                        {"path": [key, selector(value, i), k], "label": k, "words": words([k], [k]),
                         "text": literal(default, plain=True)} for k, default in offered(item).items()]
        else:
            leaves(top["fields"], [key], value, [key])
    for e in entries:
        names = e.pop("names")
        e["refused"] = refused if refused and refused["name"] in names else None
    return [{"title": e["title"], "refused": e["refused"], "fields": e["fields"]} for e in entries]


def entry(title: str, names: list[str], path: list, value, tasks: bool = False) -> dict:
    fields: list[dict] = []
    leaves(fields, path, value, [], tasks)
    return {"title": title, "names": names, "fields": fields}


def offered(item: dict) -> dict:
    """The options a delegator entry's strategy takes that it does not
    write, each with the default the reader gives it; none for a strategy
    the reader does not know. Required options are written, or refused."""
    strategy = strategies.STRATEGIES.get(item.get("strategy")) if isinstance(item.get("strategy"), str) else None
    if strategy is None:
        return {}
    return {k: o.default for k, o in strategy.options.items() if k not in item and o.default is not None}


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


def leaves(fields: list[dict], path: list, value, label: list[str], tasks: bool = False) -> None:
    """Each value under path a form can show, as a field; with tasks, of an
    app whose demand counts tasks."""
    if isinstance(value, dict):
        for k, v in value.items():
            leaves(fields, [*path, k], v, [*label, k], tasks)
    elif isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
        for i, item in enumerate(value):
            tag = item.get("capability") or item.get("name") or (f"round {item['round']}" if "round" in item else None)
            leaves(fields, [*path, selector(value, i)], item, [*label, str(tag) if tag is not None else str(i + 1)], tasks)
    else:
        shown = literal(value, plain=True)
        if shown is not None:
            fields.append({"path": path, "label": " · ".join(label), "words": words(path, label, tasks), "text": shown})


# Each key a scenario file holds a value under, as a person reads it, with its
# unit. A key not here is said by plain(). A capability's name is put where
# {} is.
WORDS = {
    # the file
    "name": "Name", "seed": "Seed of the run's draws", "rounds": "Rounds to run", "candidate": "Candidate rule set",
    # a capability
    "runner": "Runner", "hold_ms": "Time each job is held, milliseconds",
    # an orchestrator
    "self_stake_lpt": "Own stake, LPT", "ticket_face_micro_usdc": "Ticket face value, micro-USDC",
    "strategy": "Strategy", "enter_round": "Round it enters in",
    "switch_cost_micro_usdc": "Cost of a switch of capability, micro-USDC", "patience_rounds": "Patience, rounds",
    "step_millionths": "Step, millionths", "unpaid_rounds": "Rounds unpaid before it leaves",
    "least_fees_micro_usdc": "Least fees to stay, micro-USDC", "validator": "Validator role",
    "late_rounds": "Rounds late", "validator_group": "Validator group",
    "fail_millionths": "Jobs that fail, millionths", "flip_rounds": "Rounds between flips",
    "reward_cut_millionths": "Reward cut, millionths", "fee_kept_millionths": "Fees kept, millionths",
    "owner": "Owner", "count": "How many",
    "cash_micro_usdc": "Operator's working capital at the start, micro-USDC",
    "cover_rounds": "Rounds of its last loss its cash must cover",
    "lpt_price_micro_usdc": "Stated price of a sale of LPT, micro-USDC per LPT",
    # an offer, of the capability put where {} is
    "capability": "Capability of this offer", "price_micro_usdc": "{} price, micro-USDC per job",
    "capacity": "{} capacity, jobs at once", "cost_micro_usdc": "{} cost to the node, micro-USDC per job",
    # an app
    "budget_micro_usdc": "Budget, micro-USDC", "route": "Route", "demand": "{} demand, jobs a round",
    "vary_millionths": "Demand varies by up to, millionths", "send": "How it sends jobs",
    "first_route": "First route", "via": "Way to the network", "steps": "Calls per task",
    # a delegator
    "lpt": "Stake, LPT", "start_on": "Node it starts on", "chance_millionths": "Chance of a move, millionths",
    "fee_rounds": "Rounds of fees it weighs", "yield_rounds": "Rounds of yield it weighs",
    "look_every_rounds": "Looks once every, rounds",
    "look_offset_rounds": "Rounds its first look is moved on by", "least_gain_millionths": "Least gain to move, millionths",
    "placing": "Where its moves go",
    # [buyback] and a trader's trades
    "pool_usdc_micro_usdc": "Pool's USDC at the start, micro-USDC", "pool_lpt": "Pool's LPT at the start, LPT",
    "buys": "When it buys", "usdc_in_micro_usdc": "USDC it buys LPT with, micro-USDC", "lpt_in": "LPT it sells, LPT",
    "add_usdc_micro_usdc": "USDC it adds to the pool, micro-USDC", "add_lpt": "LPT it adds to the pool, LPT",
    # a fault
    "service": "Service that stops", "node": "Node", "round": "Round it is announced in", "from_round": "Round it stops in",
    "back_round": "Round it is back in", "late_blocks": "Blocks late",
    # a value [deployment] sets or an announcement changes
    "node_cut_millionths": "Node cut of fees, millionths",
    "node_emission_share_millionths": "Nodes' share of new LPT, millionths",
    "validator_emission_share_millionths": "Validators' share of new LPT, millionths",
    "treasury_emission_share_millionths": "Treasury's share of new LPT, millionths",
    "reward_delay_rounds": "Reward delay, rounds", "validator_set_size": "Validator set size, nodes",
    "unbonding_period_rounds": "Unbonding period, rounds",
    "buyback_burn_ppm": "Share of bought LPT burned, millionths",
    "buyback_treasury_ppm": "Treasury's share of bought LPT not burned, millionths",
    "buyback_validator_ppm": "Validators' share of bought LPT not burned, millionths",
}
# A gateway app's demand: it counts tasks, each `steps` calls (jobs) to one node.
TASKS = "{} demand, tasks a round"
# A list a value sits in, the next part of its label naming its item: what is said before the value.
WITHIN = {"may_offer": "offer it may make", "demand_from": "from {}", "trades": "trade of {}"}
ROUND_OF = {"demand_from": "Round this demand starts in", "trades": "Round of this trade"}  # an item's own round
UNITS = (("_micro_usdc", ", micro-USDC"), ("_millionths", ", millionths"), ("_ppm", ", millionths"),
         ("_wei", ", wei"), ("_lpt", ", LPT"), ("_rounds", ", rounds"), ("_seconds", ", seconds"), ("_ms", ", milliseconds"))


def plain(key: str) -> str:
    """A key not in WORDS, said plainly: its words, then its unit; a key
    with no name as the file writes it."""
    if not key:
        return '""'
    for end, unit in UNITS:
        if key.endswith(end) and key != end[1:]:
            return (key[:-len(end)].replace("_", " ") + unit).capitalize()
    return key.replace("_", " ").capitalize()


def words(path: list, label: list[str], tasks: bool = False) -> str:
    """A field in words, from its label's parts (its keys, and the names
    leaves() tags a list's items with): the value's own key from WORDS, of
    the capability it is of, after the list item that holds it, as "From
    round 2: caption demand, jobs a round". Which part is which is read from
    the field's path, never from the names: a part whose step in the path is
    not a key names a list's item, and a key of an app's demand names a
    capability, so a capability may be named as any key is. With tasks, the
    demand is a gateway app's, in tasks."""
    item = [not isinstance(step, str) for step in path[len(path) - len(label):]]  # label[i] names a list's item
    before, capability, within = [], "", None
    key = label[-1]
    for i, k in enumerate(label[:-1]):
        if item[i]:
            continue
        if item[i + 1]:  # k is a list of tables, label[i + 1] the item that holds the value
            if k in WITHIN:
                before.append(WITHIN[k].format(label[i + 1]))
                within = i
            if k in ("offers", "may_offer"):
                capability = label[i + 1]
        elif k == "demand" and i == len(label) - 2:  # the value is an app's demand of the capability its key names
            capability, key = label[-1], "demand"
    if key == "round" and within == len(label) - 3:  # the item's own round
        return ROUND_OF[label[within]] + f" ({label[within + 1]})"
    if key in WORDS:  # only the fixed table is a template: a key the file writes is never formatted
        said = (TASKS if tasks and key == "demand" else WORDS[key]).format(capability).strip()
    else:
        said = plain(key)
    if before:
        return ", ".join(before).capitalize() + ": " + said[:1].lower() + said[1:]
    return said[:1].upper() + said[1:]


def selector(items: list[dict], i: int):
    """How a path names items[i]: by the first of its name, capability or
    round that no other item of the list shares, as {"name": "studio"},
    so a path still names it after the list is reordered; else by its
    position."""
    for key in IDENTIFIED_BY:
        mine = items[i].get(key)
        if isinstance(mine, (str, int)) and not isinstance(mine, bool) \
                and sum(item.get(key) == mine for item in items) == 1:
            return {key: mine}
    return i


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
        if re.fullmatch(r"[+-]?[0-9]+(?:[,_][0-9]+)*", text):
            return int(re.sub(r"[,_]", "", text))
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
    character as it was. Each change is found by trying each place a value
    is written that holds the old one, and keeping the one whose text reads
    as the file with that value, and only that value, changed. A delegator's
    option the file does not write (offered()) set to other than its default
    is one `key = value` added to its entry (added())."""
    doc = tomllib.loads(text)
    places = [where(doc, path) + (typed_text,) for path, typed_text in sets]  # before any change renames an item
    for path, default, typed_text in places:
        # Whether it is added or replaced is read from the file as the sets before it left it: an option an
        # earlier set added is replaced as any written value is.
        adding = default is not None and path[-1] not in walk(doc, path[:-1])
        old = default if adding else at(doc, path)
        value = typed(old, typed_text)
        if value == old and type(value) is type(old):
            continue
        expected = copy.deepcopy(doc)
        walk(expected, path[:-1])[path[-1]] = value
        text = added(text, path, value, expected) if adding else placed(text, path, old, value, expected)
        doc = expected
    return text


def where(doc: dict, path: list) -> tuple[list, int | str | None]:
    """path with its items given by position (concrete()), and None; or, for
    an option a delegator entry is offered and does not write, its entry's
    path and the key, and the option's default."""
    try:
        return concrete(doc, path), None
    except Unplaced:
        if len(path) != 3 or path[0] != "delegators" or not isinstance(path[-1], str):
            raise
        item = walk(doc, path[:-1])
        if not isinstance(item, dict) or path[-1] not in offered(item):
            raise
        return [*concrete(doc, path[:-1]), path[-1]], offered(item)[path[-1]]


def added(text: str, path: list, value, expected: dict) -> str:
    """text with `key = value` added to the entry at path[:-1]: a line of its
    own in a table, after its last line that writes a value and indented as
    it, or before the closing brace of an inline table, as `, key = value`.
    Each place is tried, and one whose text reads as expected kept."""
    pair = f"{path[-1]} = {literal(value)}"
    lines = [line for line in re.findall(r"[^\n]*(?:\n|$)", text) if line]
    fits = []
    for i, line in enumerate(lines):
        body = line.rstrip("\r\n")
        indent = body[:len(body) - len(body.lstrip(" \t"))]
        head = "".join(lines[:i + 1])
        if body == line:  # the last line, with no line end: the new line takes the file's
            head += "\r\n" if "\r\n" in text else "\n"
            new = indent + pair
        else:
            new = indent + pair + line[len(body):]
        candidate = head + new + "".join(lines[i + 1:])
        if reads_as(candidate, expected):
            fits.append((i, candidate))
    writes = [c for i, c in fits if "=" in lines[i] and not lines[i].lstrip().startswith(("#", "["))]
    if writes:
        return writes[-1]
    if fits:
        return fits[0][1]
    for m in re.finditer(r"}", text):
        end = len(text[:m.start()].rstrip())
        candidate = text[:end] + ", " + pair + text[end:]
        if reads_as(candidate, expected):
            return candidate
    raise Unplaced(f"{shown(path)} could not be added to the file's text")


def reads_as(candidate: str, expected: dict) -> bool:
    try:
        return same(tomllib.loads(candidate), expected)
    except (tomllib.TOMLDecodeError, ValueError):
        return False


def same(a, b) -> bool:
    """a == b, a NaN equal to a NaN of its sign: a file may hold TOML's nan,
    which never equals itself, so a text read twice would never read the same."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same, a, b))
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return math.copysign(1, a) == math.copysign(1, b)
    return a == b


def at(doc, path: list):
    """The value at path, one a form changes, or Unplaced."""
    value = walk(doc, path)
    if not path or not isinstance(path[-1], str) or literal(value) is None:
        raise Unplaced(f"{shown(path)} is not a value the form changes")
    return value


def walk(doc, path: list):
    """The value at path, its items named as selector() names them, or Unplaced."""
    value = doc
    for step in concrete(doc, path):
        value = value[step]
    return value


def concrete(doc, path: list) -> list:
    """path with each item a selector names given as its position in the
    file as it is now, or Unplaced when the file holds no such value."""
    out, value = [], doc
    for step in path:
        if isinstance(value, list) and isinstance(step, dict) and len(step) == 1:
            (key, mine), = step.items()
            found = [i for i, item in enumerate(value) if isinstance(item, dict) and item.get(key) == mine]
            if len(found) != 1:
                raise Unplaced(f"{shown(path)} is not in the file: it holds {len(found)} entries whose {key} is {mine}")
            step = found[0]
        if isinstance(value, dict) and isinstance(step, str) and step in value:
            value = value[step]
        elif isinstance(value, list) and isinstance(step, int) and not isinstance(step, bool) and 0 <= step < len(value):
            value = value[step]
        else:
            raise Unplaced(f"{shown(path)} is not in the file")
        out.append(step)
    return out


def shown(path: list) -> str:
    """A path as a sentence names it."""
    return " · ".join(str(next(iter(step.values()))) if isinstance(step, dict) else str(step) for step in path)


def placed(text: str, path: list, old, value, expected: dict) -> str:
    for m in re.finditer(r"=[ \t]*", text):  # every place a value is written, whatever its key's spelling
        end = value_end(text, m.end())
        if end is None or reads(text[m.end():end]) != old:  # a quick look first: only a place holding old can be it
            continue
        candidate = text[:m.end()] + literal(value) + text[end:]
        try:
            if tomllib.loads(candidate) == expected:
                return candidate
        except (tomllib.TOMLDecodeError, ValueError):
            continue
    raise Unplaced(f"{shown(path)} could not be found in the file's text")


@functools.lru_cache(maxsize=4096)
def reads(written: str):
    """The value a TOML value's text reads as, or None (not to be changed: it may be kept)."""
    try:
        return tomllib.loads("v = " + written)["v"]
    except (tomllib.TOMLDecodeError, ValueError):
        return None


def value_end(text: str, i: int) -> int | None:
    """Where the value written at text[i] ends, or None for one a form does
    not change in place (an inline table)."""
    if i >= len(text):
        return None
    c = text[i]
    if c in "\"'" and text.startswith(c * 3, i):  # a multi-line string, which may end in up to two more quotes
        j = i + 3
        while j < len(text):
            if c == '"' and text[j] == "\\":
                j += 2
                continue
            if text.startswith(c * 3, j):
                end = j + 3
                while end < len(text) and text[end] == c and end < j + 5:
                    end += 1
                return end
            j += 1
        return None
    if c in "\"'":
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
