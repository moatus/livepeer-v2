# Study formats

What a study may say, the scorecard a run of it leaves, the notes kept
about it, the standing computed from them, and the codes a study is
refused with. This folder is a freeze seam (`SEAMS.md`): a key, a figure,
a kind of note or a code is added here, with an example and a wrong folder
where a reader can show it, in a change of its own before the code that
acts on it. A key is added, never renamed. `../check` reads every folder
here on every change, with the reader `../folder.py`.

| File | Is |
|---|---|
| `node-share/` | A study folder: one setting, the baseline and one variant that sets the node's share of a fee to 65%, at one seed, and two notes, a finding and a review of it |
| `wrong/<CODE>-<what>/` | Study folders the reader refuses, each with the code its name begins with: one for each code a reader gives without a run |
| `wrong/STUDY_UNREADABLE-seed-twice/` | A seed given twice |
| `wrong/SETTING_REFUSED-no-value/` | A variant that sets a value its setting's file does not hold |
| `wrong/SETTING_REFUSED-candidate-in-setting/` | A setting whose file names a candidate |
| `wrong/TOO_FEW_RUNS-same-value/` | A variant that sets the value the file already holds: two cells, one run |
| `wrong/NOTE_UNREADABLE-no-assumes/` | A finding that does not say what it assumes |
| `wrong/NO_FINDING/` | A review of a finding nobody wrote |

`node-share/` has no `scorecard.json`, which only a run writes. Its notes
speak of the digest `0` × 64, which no scorecard has: they are read for
their form, and count toward no standing. The figures its finding quotes
are the ones its two cells give when run.

Whole numbers only: micro-USDC, wei, millionths. Every file is UTF-8.

## Quick start

From the root of the checkout, with a copy of `node-share/` without its
`notes/` as the folder:

```sh
studies/study run <folder>
studies/study note <folder> --kind finding --by <name> --model <provider/model> \
  --assumes-file <file> --text-file <file>
studies/study check <folder>
```

`run` writes the scorecard; `note` writes the finding, its `assumes` and
`text` read from the two files; `check` gives the standing, `draft` here.

To read each node's LPT, give each orchestrator an `owner` no other entry
has, and a strategy that claims (`claim_due`): `owners.lpt_wei` sums by
owner, so it then has a row for each node. A buy after the drain is
credited too late for any claim in the run. With `buys = "on_schedule"`
and at least `reward_delay_rounds` rounds after the last buy that credits
anything, nodes claim their shares of what the buys credit, under R-28;
what they do not earn stays in Claims.

## The study folder

```text
<study>/study.toml                  written by its author
        settings/*.toml             scenario files (simulator/formats/README.md)
        scorecard.json, page.html   written by `study run`
        runs/                       the run folders, as the sweep names them; may be absent
        notes/<n>-<kind>-<by>.toml  each written once
```

A study names no file outside itself. Every other file in the folder is
left alone.

**study.toml** holds these keys and no other (else `STUDY_UNREADABLE`):

| Key | Is |
|---|---|
| `question` | The question, a sentence, not empty |
| `decision` | The decision it informs, not empty |
| `by` | Its author's name, with at least one letter or digit |
| `model` | `<provider>/<model>`, as a `Built-by:` trailer names it, or `person` |
| `seeds` | One or more whole numbers from 0, each once |
| `[[settings]]` | One or more settings |
| `[[variants]]` | None or more variants |

```toml
question = "How much of a job fee can the network take before a node with no stake cannot cover the job?"
decision = "The node's share of a fee at deployment"
by = "Sol"
model = "anthropic/claude-opus-5-5"
seeds = [41]

[[settings]]
name = "small"
scenario = "settings/small.toml"
says = "Nodes with no, 100 and 900 LPT. The entrant's job costs 0.32 USDC against its 0.50 USDC price (assumed). One buy after the drain"

[[variants]]
name = "node-65"
says = "The node keeps 65% of each fee"
set = { "deployment.node_cut_millionths" = 650000 }
```

**A setting** is `name`, `scenario`, `says` and, optionally, `set`.
`scenario` is the path of a scenario file in the study's `settings/`
folder, relative to the study. `says` states what the cast is, what was
changed from its source, and what the file does not hold about its price.
`set` sets values in the file as a variant's does, so one file is two
settings at two prices. The price is never written by hand: the scorecard
states it from the scenario each cell ran.

**A variant** is `name`, `says`, and one or both of `set` and `candidate`.
`set` is a table of the sweep's paths (`simulator/sweep.py`: the dotted
shorthand, in which a list's entry is named by its name, capability or
round, as `orchestrators.entrant.self_stake_lpt`, or a JSON list) to
values: a whole number, a string, or a list of them. Each value is set in
the setting's scenario text by the scenario text's own rewrite, which
changes that value and no other character; the scenario reader then reads
the text. A path must already hold a value in the file, so the baseline's
value is always written there. Every path of a table is found in the text
as it is before any of them is set, so a value that renames an entry
(`"orchestrators.entrant.name" = "newcomer"`) moves no other path that
names it. The seed is never set, in either spelling (`seed`, `["seed"]`):
a cell's seed is one of `seeds`. The tool does not judge whether a change is one change: the
name and `says` state it, and the scorecard lists every path, its
baseline value and its new one. `candidate` names a candidate rule set:
it becomes the top-level `candidate` key of the variant's cells' text
(`simulator/formats/README.md`), added by the scenario text's own rewrite,
and the scenario reader reads it. A variant that names one this checkout
does not hold is refused when it is run (`SETTING_REFUSED`, with the
reader's `NO_CANDIDATE`). A setting's file names no candidate (else
`SETTING_REFUSED`, `CANDIDATE_IN_SETTING`): the baseline is the
rulebook's, and a candidate is a variant.

A name is letters, digits, `.`, `_` and `-`, starting with a letter or
digit, and is given once among the settings and once among the variants.
No variant is named `baseline`.

**The baseline** is each setting as written. **A cell** is a setting, the
baseline or a variant, and a seed, which replaces the file's. Its text is
the setting's file with the setting's values set, then the variant's
(whose paths are found in that text), then its candidate, then the seed. The cells are in this order: setting by setting as the file
lists them, in each the baseline then each variant, in each every seed as
`seeds` lists them. A cell is named in text `<setting>/<variant>/<seed>`,
the baseline's variant as `baseline`.

**The grid** is every cell. A run is a cell's text under one rule set (the
rulebook's, or the rulebook's with one candidate). A study whose cells are
fewer than two different runs is refused `TOO_FEW_RUNS`: one setting, no
variant and one seed, or a variant that sets only the values the file
already holds. A study with no variant shows how far seeds or settings
spread, and no difference.

**Like with like.** A changed `[deployment]` value is announced with 7
rounds of notice, so a cell that changes one starts on a later chain round
than one that changes none, and mints differently: in `node-share/`
without its set-size value, a node share of 50%, which is the rulebook's,
began on chain round 2 and minted 2,417.796 LPT where 65% began on round 9
and minted 2,403.871: 13.925 LPT that is the clock's, not the share's. A
variant whose run's `first_chain_round` is not its baseline's is refused
`CLOCK_DIFFERS`. The fix is a value in the scenario: the setting's file
carries a `[deployment]` value that is not the rulebook's (here
`validator_set_size = 4`), so every cell announces one and starts on the
same round. The refusal names this fix. The value must be one the cast
does not exercise, as the set size is where no validator is named; in a
cast that exercises every such value, the baseline cannot be the rulebook
untouched. A grouped ticket face is likewise the file's
`ticket_face_micro_usdc`, said in `says`.

## The scorecard

`study run` runs every cell the fast way (`simulator/sweep.py`) and writes
`scorecard.json`: one fixed set of figures for every cell, read from its
run folder by the entries of `simulator/measures.py`, which read the
record through `record.read` and `report.py`'s accounts and owners and do
none of a rule's arithmetic. It is written only when every cell's run ends
`RECONCILED`.

```json
{
  "format": 1,
  "inputs": {"study.toml": "<sha256>", "settings": [{"name": "small", "scenario": "settings/small.toml", "sha256": "<sha256>"}]},
  "core": "<the commit that ran, 40 hex digits>",
  "entries": [{"key": "no_stake.jobs", "unit": "count", "how": "read", "from": "<what it is read from>", "assumes": null}],
  "cells": [{"setting": "small", "variant": null, "seed": 41, "candidate": null, "candidate_says": null,
             "run": "seed-41-<12 hex digits>", "outcome": "RECONCILED", "rulebook": "<run.json's rulebook>",
             "first_chain_round": 9, "rounds": 12, "warnings": [], "set": [], "price": {}, "figures": {}}],
  "differences": [{"setting": "small", "variant": "node-65", "seed": 41, "figures": {}}],
  "ranges": [{"setting": "small", "variant": null, "seeds": [41], "figures": {}, "differences": null}],
  "digest": "<sha256>"
}
```

- `format` is 1.
- `inputs` is the SHA-256, in lower-case hex, of the bytes of `study.toml`
  and of each setting's scenario file, the settings by name in code-point
  order. `study check` compares it with the folder's own files.
- `core` is the commit of the checkout that ran.
- `entries` is one per figure key, in the order of the table below: its
  `key`, its `unit` (`count`, `micro_usdc`, `wei`, `millionths` or
  `word`), `how` it is had, `read` (a field of the record, or a sum of
  one) or `derived` (from several fields under an assumption), `from`,
  what it is read from in words, `assumes`, the assumption of a derived
  figure, else null, and `rows`, `"owner"` for a figure given by owner,
  else null. The page prints `how` as a column.
- A cell holds `setting`; `variant`, null for the baseline; `seed`;
  `candidate`, the rule set its run named, from its record (null for the
  rulebook's, as for every record without the field); `candidate_says`,
  `one implementation: the calculator; no contract` when `candidate` is not
  null, else null; `run`, its run folder's name under `runs/`; `outcome`,
  its run's outcome code; `rulebook`, `first_chain_round` and `rounds`, as
  its `run.json` holds them; `warnings`, the codes of its run's warnings in
  their order; `set`, each value its text sets, in order, as `{"path",
  "by", "baseline", "value"}`, `by` being `setting` or `variant` and
  `baseline` the value it replaced (for a variant's path, the baseline
  cell's value), values as TOML gives them; `price`; and `figures`.
- `price` is `"none"` when the cell's scenario has no `[buyback]`, else
  `{"buyback": <its [buyback] table as the scenario holds it>,
  "micro_usdc_per_lpt": <pool_usdc_micro_usdc ÷ pool_lpt, floored>,
  "traders": [<the names of its [[traders]] entries, in the file's
  order>]}`. A setting's price is its baseline cells'.
- `figures` maps each key of the table below to its figure. A figure is a
  value, or `{"value": null, "why": "not_applicable" | "missing", "note":
  "<why, in words>"}`: `not_applicable` when the cast has no such thing,
  `missing` when the record cannot say, its note saying what would add it.
  A zero is a figure. A `count`, `micro_usdc` or `millionths` figure is a
  JSON whole number; a `wei` figure a decimal string, as the record writes
  wei; a `word` figure a string. These are the number figures; a `word`
  is not. A figure given by owner is `{"rows": {"<owner>": <figure>}}`, one
  row for each owner the cell's scenario names, or the null when it names
  none.
- `differences` is one per variant cell, in the cells' order, with every
  key of `figures`: the variant's figure less the baseline's, same setting
  and seed, in the figure's own encoding (a `wei` difference a decimal
  string, which may begin with `-`). Where either is null, so is the
  difference, with the variant's reason if it is null, else the
  baseline's. `no_stake.reward` is given for both and not subtracted:
  `{"baseline": <its figure>, "variant": <its figure>}`, each a word or a
  null. A figure given by owner has a row for each owner of either cell: a
  difference where both cells name that owner, else the null
  `not_applicable` saying which cell does not; it is the null only when
  neither cell names an owner.
- `ranges` is one per setting and baseline or variant, in the cells'
  order, over its seeds: `figures` maps each number figure's key to
  `{"lowest", "highest"}`, in the figure's own encoding (`wei` as decimal
  strings, compared as whole numbers), and `differences` does so for each
  number difference (null for the baseline). A figure given by owner has
  its rows' ranges as rows. A figure, or a row, null or absent at any seed
  has the null as its range. A word has no range. There is no mean.
- `digest` is the SHA-256, in lower-case hex, of the UTF-8 bytes of the
  JSON text of `{"inputs": <inputs>, "cells": [{"setting", "variant",
  "seed", "figures"} of each cell, in order], "differences":
  <differences>}`, its keys sorted by code point, with no white space and
  every character outside ASCII written as a `\u` escape (Python's
  `json.dumps(x, sort_keys=True, separators=(",", ":"))`). `core`, the run
  folders' names and everything else the cells hold are not in it, so the
  same figures on another commit have the same digest. `study check`
  refuses a scorecard whose digest is not its figures' (`SCORECARD_DIFFERS`).

**The figures.** Sums are over every round line of the record; shares are
over the file's rounds. A node with no stake is one whose `stake_wei` is 0
in every round line. With no such node, every `no_stake` figure is
`not_applicable`; without `[buyback]`, every `buy` figure is.

| Key | Unit | Read from |
|---|---|---|
| `no_stake.jobs` | count | Succeeded job lines to the nodes with no stake |
| `no_stake.fees_micro_usdc`, `no_stake.kept_micro_usdc`, `no_stake.cost_micro_usdc` | micro_usdc | Those nodes' `fees`, `kept` and `cost`; the cost is the file's, assumed |
| `no_stake.reward` | word | `claimed` when one of those nodes claimed, else `earned_not_claimed` when one has an `eligible_wei` above 0, else `none_earned` |
| `no_stake.cash_run_micro_usdc`, `no_stake.cash_to_delay_micro_usdc` | micro_usdc | Derived: the least starting cash that never runs out, over the file's rounds and over its first `reward_delay_rounds`, each job's cost paid before it and its part of the round's `kept` received after it |
| `minted_wei` | wei | The nodes' `minted_wei` and the rounds' `validator_pay` |
| `burned_wei` | wei | The buys' `burned_wei` |
| `net_wei` | wei | `minted_wei` less `burned_wei`: the run's own change in supply. LPT a buy credits to nodes and no node claims stays in Claims until R-28's closing burn, which the run does not reach |
| `earned_unminted_wei` | wei | `eligible_wei` less `minted_wei`: earned at a full score, not minted by the end |
| `buy.usdc_micro_usdc`, `buy.lpt_wei`, `buy.held_after_micro_usdc` | micro_usdc, wei, micro_usdc | `run.json`'s `buyback`: what the buys spent and bought, and the network's USDC held after |
| `buy.bonded_wei`, `buy.free_wei` | wei | LPT bought and bonded: 0 under the rulebook, under a candidate the record's field for it; free is bought less burned less bonded |
| `capital_used_millionths` | millionths | The sweep's `capital_used`, floored to millionths |
| `largest_stake_share_end_millionths`, `largest_stake_share_max_millionths` | millionths | The sweep's `largest_stake_share_end` and `largest_stake_share_max`, floored |
| `kinds.apps.usdc_micro_usdc`, `kinds.apps.lpt_wei`, and the same for `kinds.operators` and `kinds.delegators` | micro_usdc, wei | `report.py`'s accounts: settled, kept less cost, fee parts, minted parts. A validator's pay is in the LPT of the holders it is paid to, and is no key of its own |
| `kinds.unallocated_wei` | wei | `report.py`'s accounts: minted LPT no kind holds, a candidate's bought bonds left out of the kinds' LPT. `missing` when the run's buys credited LPT to the nodes' or validators' pots (R-28), which the holders' parts hold together with minted LPT |
| `owners.usdc_micro_usdc`, `owners.lpt_wei` | micro_usdc, wei | Given by owner: `report.py`'s owners, by `owner`, each one's net USDC and LPT. A scenario that names no owner has the null, `not_applicable` |
| `self_pay.break_even_micro_usdc_per_lpt`, `self_pay.k_millionths` | micro_usdc, millionths | Nothing yet: `missing`. A self-payment is run as a variant whose scenario states the amount, the owner, the cost and the rounds |

**Owners, worked.** The layout only; the amounts are made up. A setting
`small` whose file names no owner, and a setting `owned` whose app and
holder are both `owner = "ann"`, with a variant `holder-to-bo` that sets
`delegators.holder.owner = "bo"`, at seed 41:

```json
"cells": [
  {"setting": "small", "variant": null, "seed": 41, "figures": {
    "owners.usdc_micro_usdc": {"value": null, "why": "not_applicable", "note": "the scenario names no owner"},
    "owners.lpt_wei": {"value": null, "why": "not_applicable", "note": "the scenario names no owner"}}},
  {"setting": "owned", "variant": null, "seed": 41, "figures": {
    "owners.usdc_micro_usdc": {"rows": {"ann": -50000000}},
    "owners.lpt_wei": {"rows": {"ann": "10000000000000000000"}}}},
  {"setting": "owned", "variant": "holder-to-bo", "seed": 41, "figures": {
    "owners.usdc_micro_usdc": {"rows": {"ann": -50000000, "bo": 0}},
    "owners.lpt_wei": {"rows": {"ann": "4000000000000000000", "bo": "6000000000000000000"}}}}
],
"differences": [
  {"setting": "owned", "variant": "holder-to-bo", "seed": 41, "figures": {
    "owners.usdc_micro_usdc": {"rows": {"ann": 0,
      "bo": {"value": null, "why": "not_applicable", "note": "bo is no owner in the baseline"}}},
    "owners.lpt_wei": {"rows": {"ann": "-6000000000000000000",
      "bo": {"value": null, "why": "not_applicable", "note": "bo is no owner in the baseline"}}},
    "no_stake.reward": {"baseline": "none_earned",
      "variant": {"value": null, "why": "not_applicable", "note": "every node has stake"}}}}
],
"ranges": [
  {"setting": "owned", "variant": "holder-to-bo", "seeds": [41], "figures": {
    "owners.lpt_wei": {"rows": {"ann": {"lowest": "4000000000000000000", "highest": "4000000000000000000"},
                                "bo": {"lowest": "6000000000000000000", "highest": "6000000000000000000"}}}},
   "differences": {
    "owners.lpt_wei": {"rows": {"ann": {"lowest": "-6000000000000000000", "highest": "-6000000000000000000"},
      "bo": {"value": null, "why": "not_applicable", "note": "bo is no owner in the baseline"}}}}}
]
```

(The cells and ranges are cut to the keys shown; `no_stake.reward` shows a
pair whose variant has no node with no stake.)

USDC and LPT are never added together. A margin, kept less cost, is a
subtraction the page shows; the file holds no figure for it.

`page.html` is the comparison for a person, of the scorecard's digest
only. No note rewrites it.

## Notes

A note is a file `notes/<n>-<kind>-<by>.toml`, written once: `<n>` is its
number, a whole number from 1 written without leading zeros, one note to a
number, the newest being the highest; `<kind>` is its `kind`; `<by>` is
its `by` in lower case, each run of characters other than `a` to `z` and
`0` to `9` one `-`, with none at either end. The tool creates a note file
and never rewrites one (`NOTE_EXISTS`). Any other file in `notes/` is
`NOTE_UNREADABLE`.

```toml
kind = "review"
by = "Terra"
model = "openai/gpt-5"
written = "2026-12-06"
about = "<digest>"
verdict = "holds-if"
finding = 1
text = """Holds where every job has one price and the node shares no fee..."""
```

Every note holds `kind`, `by`, `model` (as `study.toml`'s), `written`
(a date, `YYYY-MM-DD`, as a string) and `about` (the digest of the
scorecard it speaks of, 64 lower-case hex digits), and its kind's keys,
and no other (else `NOTE_UNREADABLE`):

| Kind | Also holds | Is |
|---|---|---|
| `finding` | `text`, `assumes` | The author's conclusion, and what it assumes |
| `context` | `text` | Something a reader should know beside the figures |
| `challenge` | `text` | A doubt about the study, its settings or its finding |
| `review` | `verdict`, `finding`, `text` | A reading of a finding: `verdict` is `holds`, `holds-if` or `does-not-hold`; `finding` is the number of the finding it is of, which the tool writes |
| `rerun` | `same`, `commit`, `differed` | Written only by `study run`: `same` is whether the run gave the scorecard's figures, and each cell's `candidate` and `candidate_says`; `commit` the 40 hex digits of the commit it ran on; `differed` each figure that differed, and each `candidate` or `candidate_says` that did, as `{cell, figure, scorecard, rerun}`, the cell named in text, the figure by its key (or `candidate`, `candidate_says`), and its two values as JSON text; empty exactly when `same` is true |
| `acceptance` | `text` | Written only on the owner's instruction, holding the owner's words |

`text` and `assumes` are not empty. A review is of the newest finding
about its digest when it is written, and names it: a review whose
`finding` is not the newest finding about the same digest numbered below
it is `NO_FINDING`; a finding numbered above it, or one about another
digest, changes nothing. It counts while that finding is still the newest.

## Standing

Computed by `study check`, the highest that holds; no file states it.

| Standing | Holds when |
|---|---|
| `not run` | No scorecard, or its `inputs` are not the folder's |
| `draft` | A scorecard of these inputs whose digest is its figures' |
| `reproduced` | The newest rerun note about the current digest says `same` |
| `reviewed` | Reproduced, and a review of the newest finding about the current digest whose `by` and model family (the text of `model` before `/`) both differ from the study's |
| `accepted` | An acceptance about the current digest |

The facts are always given beside it: each counting review's verdict (a
study reviewed as `does-not-hold` is reviewed, and says so), who ran the
counting rerun and on which commit (anyone's counts: it shows that the
figures repeat, and the facts say when it was the author's), the number
of challenges, the cells, seeds and settings and their prices, the
commit, and what an acceptance skipped. A note about an earlier digest
stays and no longer counts.

**Under a candidate** the standing reads `<standing>, under candidate
<name>`, and each cell of the scorecard, each row or column of a page or a
list that shows that cell's figures, and each JSON object a command prints
about the study names it and says `one implementation: the calculator; no
contract`. A figure is not marked apart from its cell. The run's record
decides this: a cell's `candidate` is read from its record when the
scorecard is made. It is outside the digest, so `study check` does not see
it edited; a rerun compares each cell's `candidate` and `candidate_says`
as it compares a figure, so a scorecard whose mark was edited reruns as
differing, and once that rerun's note is written (`--by`, `--model`) it is
the newest rerun note and the study is not reproduced.

Limits: `by` and `model` are declared, as `Built-by:` is; a forged folder
is not caught; the tool cannot know how seeds were chosen. Git and the
owner's acceptance are the guard.

## Refusals

A refusal is printed as `<CODE>: <what was found>`. The reader of a folder
(`../folder.py`) gives the first that applies of `STUDY_UNREADABLE`,
`SETTING_REFUSED` (a value not placed, a file that is not TOML, or a
setting's file that names a candidate),
`TOO_FEW_RUNS`, `NOTE_UNREADABLE` and `NO_FINDING`, without running
anything; the rest are given by a run or a check.

| Code | When |
|---|---|
| `STUDY_UNREADABLE` | `study.toml` is not TOML, misses a key, holds a key it may not, or a value of the wrong kind; a name or a seed is given twice; the seed is set; a setting's scenario, followed through every link, is outside the study or its `settings/` folder, or is not there |
| `TOO_FEW_RUNS` | The cells are fewer than two different runs |
| `SETTING_REFUSED` | A cell cannot be run: a `set` path holds no value in the file, the scenario reader refuses its text, it names a candidate this checkout does not hold, or its setting's file names a candidate. It is printed `SETTING_REFUSED: <cell>: <why>: <detail>`, the cell the first one refused and `<why>` `NOT_SET` for a value the file does not hold, `CANDIDATE_IN_SETTING` for a setting's file that names a candidate (its baseline cell at the first seed), else the scenario reader's code (`SCENARIO_UNREADABLE` for a file that is not TOML, `NO_CANDIDATE` for a candidate this checkout does not hold) |
| `CLOCK_DIFFERS` | A variant's run starts on another chain round than its baseline's; it names the fix |
| `NOT_RECONCILED` | A cell's run ended other than `RECONCILED`; no scorecard is written |
| `SCORECARD_DIFFERS` | The scorecard's digest is not its figures' |
| `NOTE_UNREADABLE` | A note is not TOML, misses a key, holds a key its kind may not, a value of the wrong kind, or a file name that is not its own |
| `NOTE_EXISTS` | A note file to be written exists |
| `NO_FINDING` | A review does not name the newest finding about its digest written before it, or there is none |
