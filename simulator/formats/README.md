# Simulation formats

What a scenario file may say and what a run record holds. This folder is a
freeze seam (`SEAMS.md`): a new key, kind of participant, route, strategy or
record field is added here, with an example and a wrong file, together with
the reader and the code that acts on it, in one change before anything that
builds on it, so that no commit reads a key it then ignores. A key is added,
never renamed.
`../check` reads every file here on every change.

| File | Is |
|---|---|
| `first-loop.toml` | A scenario file. Its nodes take their faces from their smallest price; its keys, a node's `ticket_face_micro_usdc`, which `../check` reads too, and an app's `demand_from`, which `routes.toml` shows, are the whole format. Any other key is refused `UNKNOWN_FIELD` |
| `routes.toml` | A scenario file with both routes, one app on each, and an app whose demand steps up at round 3 and stops at round 5 |
| `route-draws.jsonl` | Every route draw `routes.toml`'s `stake_weighted` app takes in round 2, with the point it gives among the nodes' stakes and the node chosen |
| `wrong/<CODE>.toml`, `wrong/<CODE>-<what>.toml` | Files the reader refuses, each with the code its name begins with: at least one for each scenario code |
| `draws.jsonl` | Every draw `first-loop.toml`'s round 2 takes, from the seed, a name, a round and a purpose: the first 8 bytes, big-endian, of SHA-256 of `<seed>/<name>/<round>/<purpose>`, and the jobs it gives |
| `round-2.jsonl` | `first-loop.toml`'s round 2 without `newsroom`, as a run without a chain records it in `rounds.jsonl` and `acts.jsonl`: one line per job, then the round's line |
| `refused.jsonl` | Job lines of `acts.jsonl` that did not succeed: a job paid and then failed, one the node could not take, and demand no node offers |
| `run.json` | A live run's `run.json`: what ran, under what, the explorer's figures for each chain round, and the outcome |

Whole numbers only: micro-USDC, whole LPT, millionths; wei as decimal
strings in the record.

**Prices.** A node's ticket face is its `ticket_face_micro_usdc`, or else
its smallest price. Every price is 1 to 100 whole faces
(`PRICE_NOT_ON_FACE`, a price of zero included), and the node advertises its price less one, so a job
sends exactly that many tickets.

**Names.** One name per participant; `count = n` makes `<name>-01` to
`<name>-n`. A name used twice is `DUPLICATE_NAME`; a capability, node,
route or strategy the file or the simulator does not have is
`UNKNOWN_NAME`. A file that is not TOML, misses a key, gives a value of
the wrong kind or a number too long to read is `SCENARIO_UNREADABLE`.

**Demand.** `demand` is a base number of jobs a round per capability. With
`vary_millionths` m, v = floor(base × m / 10^6) and the jobs are
base − v + (draw mod (2v + 1)), the draw's purpose `demand/<capability>`.

**Demand steps.** An app may give `demand_from`, a list of
`{ round = r, demand = { ... } }`: from the file's round r on, the app's
base demand is that table, in place of `demand` or an earlier step, and an
empty table means the app sends nothing. `vary_millionths` applies to the
base in force, with the same draws. The rounds ascend, each once, from 1
to `rounds` (else `SCENARIO_UNREADABLE`); each capability is one the file
has (else `UNKNOWN_NAME`); a step has no other key (else `UNKNOWN_FIELD`).
A step changes the app's own demand and nothing else.

**Routes.** An app's `route` names how it chooses the node for each job,
from the offers and stakes it sees at the round's start. It is one of:

- `lowest_price`: the node offering the capability at the lowest price; of
  equal prices, the name first in byte order. It takes no draw.
- `stake_weighted`: for the round's job i of a capability (i from 1), the
  draw with purpose `route/<capability>/<i>` gives the point
  floor(draw × total / 2^64), where total is the summed stake of the nodes
  offering the capability. Those nodes, in byte order of name, hold the
  points from 0 in turn, each as many as its stake in wei; the job goes to
  the node holding the point, at its price. So each job goes to a node
  with chance in proportion to its stake. When every offering node has
  zero stake, the job goes where `lowest_price` sends it.

Either route records a job with `to` null when no node offers the
capability. Route draws do not change the demand draws, so one file sends
the same jobs whatever its routes.

**The round line.** Fees and stake are read, never summed from the acts.
`kept`, `eligible_wei` and `capped_wei` are the calculator's for those fees
and that stake (R-03, R-05, R-08, R-09, R-19). `cost` is jobs served times
the file's `cost_micro_usdc`, an assumption. `carried_micro_usdc` is what was
booked and not yet settled. `capped_wei` is what the stake cap and rounding
leave of the nodes' part, not the round's never-minted amount.
The record's reader and writer refuse a round line whose own sums differ
from what they are summed from: the round's fees and stake from its nodes',
`cost` and `booked` and `unserved` from the acts, `carried` from the acts'
bookings and the settlements to date.

**The run folder.** A run leaves `runs/<name>-<UTC time>/` holding
`scenario.toml` as run, `run.json`, `acts.jsonl` and `rounds.jsonl`. The
file's round 1 is the first chain round in which every starting bond
counts, `first_chain_round`; each round line names its `chain_round`.
Rounds after the file's last are the drain: nothing is sent, and they end
when every app's settled equals its booked on every node, or after two.

**A job line.** `outcome` is `succeeded` or `refused`. A refused job
carries `code`, the door's own word: Builder Core's failure kind
(`no_offering`, `no_capacity`, `payment`, `runner_error`, ...). `to` is
the node the route named, or null when no node offers the capability.
`booked_micro_usdc` is the price when Builder Core reports an attempt as
paid, whether or not the job then succeeds, and 0 otherwise. A round
line's `unserved` counts an app's jobs of the round that did not succeed.

**run.json.** `way`, `seed`, `rounds`, `first_chain_round`, `started_utc`;
`pins`, the commit of each part that ran; `rulebook` and `deployment`;
each node's face and advertised prices; each participant's route or
strategy; the stand-ins and changed parameters; each participant's
account; `explorer`, what the explorer showed: the block its index
reached beside the chain's last block, the name it shows for each account
it lists, and for each chain round each node's fees, stake and eligible
reward and the round's capped amount; and `outcome`: its `code`, the round
it was found at (null for `RECONCILED`) and what it found.

| Outcome | When |
|---|---|
| `RECONCILED` | None of the four below |
| `SETTLED_OVER_BOOKED` | At a round's end, an app's settled to date on a node exceeds its booked to date |
| `BOOKED_UNSETTLED` | When the drain ends, an app has booked more on a node than was settled |
| `CALCULATOR_DIFFERS` | A round line's `kept`, `eligible_wei` or `capped_wei` is not the calculator's for its fees and stake, or the explorer's fees, stake, eligible reward or capped amount for that chain round is not the record's |
| `INCOMPLETE` | The run stopped early, the explorer's index did not reach the chain's last block, or the explorer does not show a node, app or delegator by its name |
