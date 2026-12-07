# Simulation formats

What a scenario file may say and what a run record holds. This folder is a
freeze seam (`SEAMS.md`): a new key, kind of participant, route, strategy or
record field is added here, with an example, and a wrong file for each
scenario refusal it adds, together with the reader and the code that acts on
it, in one change before anything that builds on it, so that no commit reads
a key it then ignores. A key is added, never renamed.
`../check` reads every file here on every change.

| File | Is |
|---|---|
| `first-loop.toml` | A scenario file whose nodes take their faces from their smallest price |
| `counted.toml` | A scenario file of counted entries: four nodes in one entry, their stakes and prices by member from lists, three apps in one, and delegators spread over the nodes by `start_on` |
| `routes.toml` | A scenario file with both routes, one app on each, and an app whose demand steps up at round 3 and stops at round 5 |
| `route-draws.jsonl` | Every route draw `routes.toml`'s `stake_weighted` app takes in round 2, with the point it gives among the nodes' stakes and the node chosen |
| `at-once.toml` | A scenario file whose runner holds each job 3 s, two apps that send at once, and the routes `lowest_price_with_capacity` and `stay_with_last` |
| `gateway-app.toml` | A scenario file with a gateway app, whose tasks are three chat calls each through the inference gateway, beside an embedded app, on two nodes at different prices: every key of "Gateway apps" |
| `at-once-acts.jsonl` | `at-once.toml`'s jobs in rounds 1 and 2 as a run without a chain records them: atlas full, two of clipper's jobs refused `no_capacity` each round, booking 0 |
| `wrong/<CODE>.toml`, `wrong/<CODE>-<what>.toml` | Files the reader refuses, each with the code its name begins with: at least one for each scenario code |
| `wrong/record-booked-no-capacity.jsonl` | A job line the record's reader refuses: a job refused `no_capacity` that books its price |
| `draws.jsonl` | Every draw `first-loop.toml`'s round 2 takes, from the seed, a name, a round and a purpose: the first 8 bytes, big-endian, of SHA-256 of `<seed>/<name>/<round>/<purpose>`, and the jobs it gives |
| `round-2.jsonl` | `first-loop.toml`'s round 2 without `newsroom`, as a run without a chain records it in `rounds.jsonl` and `acts.jsonl`: one line per job, then the round's line |
| `refused.jsonl` | Job lines of `acts.jsonl` that did not succeed: a job paid and then failed, one the node could not take, and demand no node offers |
| `run.json` | A live run's `run.json`: what ran, under what, the explorer's figures for each chain round, and the outcome |
| `moving-stake.toml` | A scenario with `[deployment]`, orchestrator strategies and delegators that move stake |
| `staggered-looks.toml` | Two entries of holders that look once in 420 rounds, one with `look_offset_rounds`: "A delegator's choices", Looking, worked |
| `decisions.json` | One round's view of `moving-stake.toml` and the acts each kind of strategy decides from it, with its draws |
| `stake-acts.jsonl` | Lines of `acts.jsonl` for every act on stake and rewards, succeeded and refused |
| `claim-round.jsonl` | Two rounds of `moving-stake.toml` in `acts.jsonl` and `rounds.jsonl`: the second holds the nodes' claims of the first and what they minted |
| `validators.toml` | A scenario with every kind of validator and a node that fails half its jobs: every key of "Validators" and "A node that serves badly" |
| `votes.jsonl` | `validators.toml`'s three rounds as a run without a chain records them in `acts.jsonl` and `rounds.jsonl`: each round's acts, then its line |
| `live-start/` | The first four rounds of a live run of `../stake-follows-fees.toml`, as its run folder, with claims, transfers and withdrawals of parts read from the chain: the record `../check` makes a report of |
| `market-calendar.toml` | A scenario whose Buyback buys on the deployment's schedule during the run, from a pool a trader moves by buying, adding depth and selling, with a node cut announced in round 1 that counts from round 8 |
| `live-market/` | A live run of `market-calendar.toml`, as its run folder: a buy or a refusal in every round and one after, the trader's trades, tickets settled before and after a buy, and the node cut's change in force from round 8, read from the chain |
| `operators.toml` | A scenario file whose orchestrators act: a later entry, `may_offer`, a switch cost, and every orchestrator strategy that acts, with demand moving from caption to dub at round 2 |
| `operator-acts.jsonl` | Lines of `acts.jsonl` for every act of an orchestrator on its entry, terms and offers: `operators.toml`'s own, the fast way, then each refusal |
| `address-acts.jsonl` | A `publish` and a `clear` line as a live run records them: the URI, the block of the receipt and the round each was first seen in |
| `wrong/record-address.jsonl` | Address lines the record's reader refuses: a clear with a URI, an empty URI, a change seen in a round other than its own, a refused one, a publication with a block and no URI or a URI and no block, a round that is not a whole number, block 0 |
| `market-calendar-faults.toml` | `market-calendar.toml`'s market and a node cut announced in round 2 that counts from round 9, with two nodes, and atlas down in rounds 5 and 6 and back in round 7 |
| `owners.toml` | A scenario whose actor holds an app, the node it pays and a holder on that node, tied together by `owner`, with `set_terms`, `flip_terms`, `claim_after_clean_round` and `follow_yield`: every key and strategy of "Owners" |
| `live-buyback/` | A live run of `../two-apps.toml` with `[buyback]` added, as its run folder: after the drain, the test pool seeded at the file's price and one buy that burned what it bought, read from the chain |
| `bonded-small.toml` | A scenario run under the candidate rule set `buy-and-bond`: two nodes that both earn fees, one with no stake, and buys on schedule, so a later round counts what each buy bonded |
| `bonded-small/` | `bonded-small.toml` run `--fast`, as its run folder: `run.json` names the candidate and each buy's `credited` holds its `bonded_wei` by node |
| `wrong/live/<CODE>.toml`, `wrong/live/<CODE>-<what>.toml` | Files the reader takes and a live run refuses, before anything is fetched or built, with the code its name begins with |

Whole numbers only: micro-USDC, whole LPT, millionths; wei as decimal
strings in the record.

**Prices.** A node's ticket face is its `ticket_face_micro_usdc`, or else
its smallest price. Every price is 1 to 100 whole faces
(`PRICE_NOT_ON_FACE`, a price of zero included), and the node advertises its price less one, so a job
sends exactly that many tickets. The advertised price is at most the
maximum price the deployment's signers pay, `max_fixed_price_usd` in
`deployments/full-local.json`, at its `wei_per_usd` one micro-USDC to the
unit: 1,000,000, so a price of up to 1,000,001 is read and one above it is
`VALUE_OUT_OF_RANGE`, naming the node and the capability.

**Names.** One name per participant. An entry of `[[orchestrators]]`,
`[[apps]]` or `[[delegators]]` may give `count = n` (1 or more): it is then
n participants, `<name>-01` to `<name>-n`, numbered as wide as n's digits
and at least two (`<name>-001` from 100), each with the entry's values;
without it the entry is one participant named `<name>`. A counted
orchestrator or app entry also claims its own name, so no participant may
take it; that name is not a participant, and anything that names a
participant (a fault, a label, an act) names a member. A counted delegator
entry does not claim its own name. Adding an entry changes no other
entry's draws; an entry's members keep their names, and so their draws,
while its count keeps its width. A name used twice is `DUPLICATE_NAME`; a
capability, node, route or strategy the file or the simulator does not have
is `UNKNOWN_NAME`. A file that is not TOML, misses a key, gives a value of
the wrong kind or a number too long to read is `SCENARIO_UNREADABLE`.

**Members that differ.** In a counted entry, an orchestrator's
`self_stake_lpt` and `ticket_face_micro_usdc`, and an offer's
`price_micro_usdc`, may each be a list instead of one number: member i
(from 1) takes item (i − 1) mod the list's length. Every other key is one
value for all members. The lists of an entry are of one length, from 1 to
its count. An empty list, a list longer than the count, lists of unequal
length, or a list in an entry without `count` is `SCENARIO_UNREADABLE`.
Each member is then read as an entry of its own, and a refusal names the
member (`PRICE_NOT_ON_FACE: node-02: ...`). A delegator's `start_on` may
name a counted orchestrator entry: member i of the delegator entry starts
on that entry's member (i − 1) mod its count.

**Capabilities.** Each capability names its `runner`, and may name
`hold_ms`, a whole number of milliseconds (else `SCENARIO_UNREADABLE`):
live, the simulator's own launcher of the unchanged runner example waits
that long before the example answers each job, so a job holds one of the
node's slots for at least that time. Without it a job is answered at once.
An offer's `capacity` is the node's runner `Capacity`: jobs at once.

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

**Jobs at once.** An app's `send` is `one_after_another` (the default) or
`at_once` (else `UNKNOWN_NAME`). In each round the apps that send at once
decide first, in the file's order, and all their jobs of the round are sent
together, as one batch, and finished; then each other app, in the file's
order, sends its jobs one after another. The record lists the batch first,
in that order: app by app, each app's jobs as it decided them. A job sent
one after another is alone at its node, so capacity never refuses it.
Live, which jobs of the batch a full node refuses is the race's. A run
without a chain assumes that the jobs of a batch all overlap: for each
node and capability, the first jobs of the batch in the record's order, as
many as the offer's `capacity`, are served, and the rest are refused
`no_capacity` and book 0. The two ways are compared on the number refused
for each node, not on whose; the comparison holds only where the runner's
`hold_ms` makes the batch overlap live. Keep each app and node under about
8 tickets a round: the unmodified node settles at most about 10 a payer
and node a round and loses the rest.

**Gateway apps.** An app's `via` is `builder_core` (the default: Builder
Core embedded in the simulator) or `inference_gateway` (else
`UNKNOWN_NAME`): the unmodified inference gateway, one process for the app.
A gateway app gives `steps`, a whole number from 1 (required, else
`SCENARIO_UNREADABLE`; on an embedded app `UNKNOWN_FIELD`). Its demand
counts tasks: its route names one node for each task, as for a job, with
the same draws, and the task is `steps` jobs to that node, one after
another, each a chat call carrying the conversation so far. Each step is an
ordinary job line, and books as one. A gateway app
- sends one call at a time: `send` is `one_after_another` (else
  `SCENARIO_UNREADABLE`);
- calls one capability, named in its demand, whose runner is `tiny-model`,
  the demos' model (else `SCENARIO_UNREADABLE`); an embedded app never
  demands a `tiny-model` capability (else `SCENARIO_UNREADABLE`);
- is served only at one ticket face: every offer and `may_offer` of its
  capability is priced at one face of its node (else `PRICE_NOT_ON_FACE`,
  naming the node), and no node offering it has `fail_millionths` (else
  `SCENARIO_UNREADABLE`), and has `capacity` 2 or more (else
  `SCENARIO_UNREADABLE`): a call may hold its slot for a moment after its
  answer, so the next call needs room beside it. So each call settles one
  near-certain ticket.
A gateway call refused for any reason but `no_offering` stops the run
(`INCOMPLETE`), in either way of running: a task is never cut short in one
way and not the other. A task whose first call no node offers sends no
other call, in both ways.
After each call, its payment must have left exactly one new winning ticket
of the app's payer in the named node's redeemer database, of the call's
price, when the call booked it, and none when it booked 0; anything else
stops the run (`INCOMPLETE`). That ticket joins the call to the
`FeeSettled` that settles it, by its signature, whatever the order the
node redeems in; the gateway's record of what the network charged is given
those joined settlements, and the run ends `INCOMPLETE` unless, at its end,
that record shows every paid call at its settled amount.
A step the gateway ran no Builder Core job for books 0 with the code
`gateway_refused`, and one Builder Core ran but the gateway did not answer
with success books as Builder Core's job did, with the code
`gateway_failed`; a live run of a gateway app with `[[faults]]` is not
built and is refused `SCENARIO_UNREADABLE`. The gateway's own retail price
is not recorded.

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

- `lowest_price_with_capacity`: for an app that sends at once, the nodes
  offering the capability by price, of equal prices the name first in
  byte order, each take as many of the round's jobs of the capability as
  its advertised `capacity`, in turn: job i goes to the first node whose
  capacity, summed with those before it, is at least i, at its price. A
  job beyond all of it goes where `lowest_price` sends it. It counts only
  the app's own jobs: another app's jobs at the same node take its room
  too, and a node may then refuse. For an app that sends one after
  another it is `lowest_price`, each job being alone at the node. It takes
  no draw.
- `stay_with_last`, option `first_route`, one of the other routes (else
  `UNKNOWN_NAME`; required, else `SCENARIO_UNREADABLE`; on another route
  `UNKNOWN_FIELD`): the node the app last paid for the capability, at its
  price, while that node still offers it. The app's view holds its own
  record of it in `me`, `last_paid`: by capability, the node of its latest
  job of the capability that booked a payment, in the record's order, at
  the round's start. With no such node, or one that no longer offers the
  capability, the job goes where `first_route` sends it, with that route's
  draws.

Every route records a job with `to` null when no node offers the
capability. Route draws do not change the demand draws, so one file sends
the same jobs whatever its routes.

**`[deployment]`.** A table of rulebook parameters, each by its name in the
shared examples' `parameters` and a whole number. The default is the
rulebook's, and a value equal to it changes nothing. A name the shared
examples do not have is `UNKNOWN_FIELD`; one with no group in R-25, fixed
at deployment (`round_length_blocks`, `claim_window_rounds`,
`notice_rounds`, ...), is `NOT_ADJUSTABLE`; a value outside R-25's range
for its group is `VALUE_OUT_OF_RANGE`; emission shares that with the
rulebook's for those not named do not sum to 10^6 are
`IDENTITY_NOT_WHOLE`, R-25's own words. The simulator changes
`node_cut_millionths` (group 1, the network's cut being the rest),
`node_emission_share_millionths`, `validator_emission_share_millionths`,
`treasury_emission_share_millionths` (2), `reward_delay_rounds` (4, 1 to
840), `validator_set_size` (5, 3 to 33) and `unbonding_period_rounds` (7,
1 to 840), and the buyback's cuts (8, below). R-25 lets the half-life and
the other buyback values change too; the simulator does not change them,
and refuses them `UNKNOWN_NAME`. No rule
changes. The deployment cannot take them: the Parameters contract holds
each group's deployment value in its code and its constructor takes none.
So a live run puts each changed group in force by the authority's
announcement (R-25), all of its values with the rulebook's for the rest,
and mines through the 7 rounds of notice at setup, in seconds; the file's
round 1 is the chain round after they count, so every round the record
holds has them. The calculator takes the same values. `run.json` lists each one in
`changed_parameters` (`name`, `value`, `rulebook`,
`counts_from_chain_round`) and in `stand_ins`, as `live-start/run.json` shows,
and a live run prints them as it starts.

**`[buyback]`.** Optional: `pool_usdc_micro_usdc` and `pool_lpt`, the
reserves the test pool is seeded with, both whole numbers of at least one
(else `SCENARIO_UNREADABLE`) whose reserve fits v2's 112 bits (else
`VALUE_OUT_OF_RANGE`); any other key is `UNKNOWN_FIELD`. They are a
stand-in for a market's price, `pool_usdc_micro_usdc / pool_lpt`
micro-USDC per LPT, and its depth; `run.json` lists them among the
stand-ins. Without it no buy runs. With it, a live run, once after the
drain, seeds the deployment's test pool from the deployer's genesis LPT and
fresh mock USDC, pokes the Buyback, sets the chain's next block one TWAP
interval on, and calls `buy()` once (R-16): the buy spends what the
network holds up to the slippage bound, swaps it for LPT at the pool and
burns the burn share of what it bought. A buy runs once a round at most,
so what one buy leaves held stays held, and the record says how much. A
fast run makes the same seed, poke and buy, once after the drain, as the
calculator's buyback case for the record's tickets.

**Buys on schedule.** `[buyback]` may name `buys`: `"after_drain"`, the
default, the one buy above; or `"on_schedule"` (any other is
`UNKNOWN_NAME`). On schedule, the run seeds the pool and pokes it at setup,
and every round it executes, the file's and the drain's, has a market step,
with one more in the round after the last it executed. In it the chain's
clock moves one TWAP interval (the latest block's time plus 3,600 s); then
each trader's trades of the round, in the file's order (none in a drain
round or the last one), and after them the operators' sales of LPT
("Operators that act on their cash"); then one `buy()`, and a `poke()` only when that buy
was refused. The run's own account calls both (anyone may, R-16). Whatever
is held at the end is recorded. A buy with nothing held, as in a round
after demand stops, is refused `NOTHING_HELD`: that is normal and leaves
the run `RECONCILED`. A run without blocks puts the seed at time
0, the poke at 1, and its n-th round's step at 1 + n × 3,600, that round's
tickets just before its buy.

**The buyback's cuts.** `[deployment]` may name R-25's group 8,
`buyback-cuts`: `buyback_burn_ppm`, the share of what a buy takes that is
burned, 0 to 10^6; and `buyback_treasury_ppm` and `buyback_validator_ppm`,
the treasury's and the validators' shares of what is not burned, each 0 to
10^6 and together at most 10^6. A value outside its range, or two cuts
that pass 10^6 together, is `VALUE_OUT_OF_RANGE`: the group is not an
identity, so never `IDENTITY_NOT_WHOLE`, and a value out of range is named
before emission shares that do not sum to the whole. The deployment's
values are 1,000,000, 0 and 0, a buy burning all it takes; a group named
in part takes them for the rest, and a file that names none, or names
those, is the record it was before. The group is announced at setup like
any other, and its values hold for the whole run: `[[announcements]]`
refuses all three `UNKNOWN_NAME`, since the calculator's buyback case
reads them as fixed for the run. The cuts move LPT only when `[buyback]`
buys. What a buy takes and does not burn goes as R-28 says: the
treasury's cut to the treasury, the validators' cut to V(R) and the rest to
N(R) of the round it is bought in, where the claims of that round and the
mint of its validator shares pay them; what nodes do not earn stays in
Claims after the run, which does not close it. `run.json`'s
`split_millionths` is the split in force for the run. Each buy that took
effect and did not burn all it took holds, as its last key (after `bought`,
and with buys on schedule after `tickets_before`), `credited`: the
`treasury_wei`, `validators_wei` and `nodes_wei` it credited, each a whole
number of wei as a string, summing to `lpt_out_wei` less `burned_wei`.
A buy that burned all it took has no `credited`, as a record from before
the key has none; the reader refuses `credited` on a poke, on a refused
buy, in another place or shape, or not summing to what was not burned.
A live run reads the split from the Parameters and `credited` from the
`BoughtCredited` event of Claims in the buy's transaction, which must be of
the buy's chain round and hand over what was bought and not burned, its
three amounts summing to that (else the run stops `INCOMPLETE`); a fast run
takes both from the calculator.
Either way each buy that credits something is also a `buy` step of the
calculator's ledger in its chain round, so a claim of that round pays its
share of N(R) and a holder's withdrawal of its parts holds it, as on the
chain. Reconciliation holds `split_millionths` to the run's and each buy's
`credited` to the calculator's ledger `buy` step for what it bought
(`CALCULATOR_DIFFERS`), and replays the record's withdrawals with those
buys. A round line's `validator_pay` and a claim's `minted_wei` stay
emission's alone.

**A candidate rule set.** A file may name, at its top level, `candidate =
"<name>"`: the run's figures are then read under that candidate rule set,
a rule the rulebook does not hold, written up in `candidates/<name>/` and
computed in the calculator's `candidates/`; absent, they are the
rulebook's. A name this checkout's calculator does not hold, or a value
that is not a name (lower case, words joined by `-`), is `NO_CANDIDATE`,
whichever way the file is run. A candidate has one implementation, the
calculator, and no contract, so it runs the fast way only: a live run of
the file, or `--estimate`, is refused `CANDIDATE_NOT_LIVE` (exit 1) before
anything is fetched or built, with no port taken and no folder made.
`run.json` names it in `candidate`, after `rulebook`; a record without the
key, every record of the rulebook's, reads as null. Under
`buy-and-bond`, a buy burns nothing: what the rulebook would burn is bonded
to the nodes whose fees paid for it, by the network's share of each node's
fees, held by the node's own address and counted from the round after the
buy, so a node's `stake_wei` rises then by what it was bonded; no act line
is written for it. Every buy that took effect then holds `credited`, with
a fourth key, `bonded_wei`, the LPT bonded to each node, by node, as
strings of wei: the four sum to what was bought less what was burned. It
is read from the ledger that took the buy, the run's and then the
replay's, never from a ledger made for that one step, which holds none of
the fees a buy bonds by. The reader refuses `bonded_wei` in a record
whose `candidate` is null. Every outcome a run under a candidate prints,
and the first line of its report, begins `Candidate <name>: one
implementation: the calculator; no contract`.

**Traders.** `[[traders]]` names a trader (`count` as for any entry) with
`strategy = "path"` (another is `UNKNOWN_NAME`) and that strategy's one
option, `trades` (missing: `SCENARIO_UNREADABLE`): a list of
`{ round = r, ... }`, the rounds ascending, each from 1 to `rounds`, each
entry exactly one of `usdc_in_micro_usdc = n` (it buys LPT: `swap` with
`usdc_micro_usdc`), `lpt_in = n` whole LPT (it sells: `swap` with
`lpt_wei`), or `add_usdc_micro_usdc = n, add_lpt = m` (it adds depth:
`mint`, which off the pool's ratio also moves the price). A round out of
order or out of range, or an entry that is not exactly one of these, is
`SCENARIO_UNREADABLE`; another key is `UNKNOWN_FIELD`; an amount whose wei
or micro-USDC passes the pool's 112 bits is `VALUE_OUT_OF_RANGE`. A file
with a trader needs `[buyback]` with `buys = "on_schedule"`
(`SCENARIO_UNREADABLE`). A trader decides nothing from the view, and the
view holds nothing about the pool: both ways send the same trades, and the
price path is their effect. It gets exactly what its trades send at setup,
fresh mock USDC and the deployer's genesis LPT. Live, a trade sends its
input to the pool, then `swap` for v2's `getAmountOut` at the reserves just
before it, as a router fills in a trade, or `mint`. A trade that would
receive nothing stops the run `INCOMPLETE`, naming it.

**Announcements.** `[[announcements]]` holds entries
`{ round = r, values = { <name> = n, ... } }`: the names, ranges and codes
of `[deployment]`, checked under the values in force at r (`UNKNOWN_FIELD`,
`NOT_ADJUSTABLE`, `VALUE_OUT_OF_RANGE`, `IDENTITY_NOT_WHOLE`; the
half-life and the buyback values `UNKNOWN_NAME`). Each group an entry
names is one act, `announce`, by the Parameters' authority `G`, in
ascending group number, entries of one round in the file's order. A group
is announced whole: the names the entry leaves out take the values in
force at r, not pending ones. A change counts from round r + 7 (R-25's
notice), which must be at most `rounds`, and a group may not be announced
again while an earlier announcement of it is pending (both
`SCENARIO_UNREADABLE`). Live, `lp2-params announce` is sent in r's chain
round and the notice is real. A refused announcement stops the run
`INCOMPLETE`. Each round line's `kept`, `eligible_wei` and `capped_wei`
are the calculator's under the values in force in that round: group 1 for
the round a fee is redeemed in, group 2 for the earning round.

**Faults.** `[[faults]]` entries each name a `service` and that service's
own keys, refused as a strategy's options are (another service's key
`UNKNOWN_FIELD`, a missing one or no `service` `SCENARIO_UNREADABLE`, a
service or node the file or the simulator does not have `UNKNOWN_NAME`):

- `service = "orchestrator"`, with `node`, `from_round` and `back_round`,
  `1 <= from_round < back_round <= rounds`. The node is down in rounds
  `from_round` to `back_round - 1`: its process is stopped at step 1 of
  `from_round` and started again at step 1 of `back_round`.
- `service = "keeper"`, with `from_round` (1 to `rounds`) and `late_blocks`
  (1 to 500): `lp2-keeper` is stopped once `from_round` has started, and
  started again once that round has lasted 50 + `late_blocks` blocks.

A value out of its range, two faults of one node whose down rounds overlap,
or two keeper faults in one round are `SCENARIO_UNREADABLE`; faults of
different nodes may run at once. A node is not down before it enters:
`from_round` is at least its `enter_round`, or the file is `SCENARIO_UNREADABLE`. A down node's offers are in no view in its
down rounds, so every route chooses among the other nodes with its ordinary
choice, or records `no_offering`; no job is sent to it, and its operator
decides nothing, nor does its validator ("Validators"). An app learns of the
fault from discovery with no lag, where a real app may first fail a job, and
`run.json` lists that among the stand-ins.

Live, a node is killed as the demo's restart kills it (SIGKILL; no pending
transaction is dropped), and its **stop block** is the chain's block read
once the process is gone, so no transaction it sent is mined after that
block unless it was sent before. Its redeemer database (`winning_tickets`)
is copied beside the run's logs and read from the copy: the rows with
`redeemed_at` null, each with its payer, face, creation round and signature,
are the candidates. The run waits until discovery no longer lists the node.
At `back_round` it starts the node again with the same keys, ports, data
directory and runner file, after reading the **start block**, and waits
until discovery and each app's Builder Core list it again. A wait that
reaches the end of its chain round, or is ready only once the round has
ended, stops the run `INCOMPLETE`, naming the fault; the apps' reading of
discovery after a stop is inside that wait. A candidate with a `FeeSettled` at or before the stop block (matched
by the signature in the redemption's input) is dropped: the node marks a
ticket redeemed only once it has processed the confirmation. The rest is the
fault's **cohort**, each ticket ending in one of four states:
`settled_down`, a `FeeSettled` after the stop block and at or before the
start block; `settled_late`, one after it; `lost`, none through the drain,
its creation round + 2 before the restart's chain round, so it had expired
(R-22) when the node came back; `unresolved`, none, though still valid at
the restart. A ticket is in the cohort of the earliest stop it is held at only, whatever
the faults' order in the file (an expired ticket stays unredeemed in the
node's database). A ticket the run's own
account sent again after the node's redemption ran out of gas is marked
`settled_by` `run`, not `node`. Without a chain every job settles in the
round it was sent, so a cohort is empty; and a stopped keeper cannot be
shown, since there are no blocks and every rule counts rounds started
(R-18): its fault is recorded with no blocks and no length, and `run.json`
lists that among the stand-ins.

A fault's acts are lines of `acts.jsonl` at step 1:
`{"round":r,"who":<node>,"act":"stop"|"start","service":"orchestrator","from_round":f,"back_round":b,"outcome":"succeeded"}`,
and for the keeper `{"round":r,"who":"Keeper","act":"stop","service":"keeper","from_round":r,"late_blocks":n,"outcome":"succeeded"}`.
At a round where one fault of a node ends and another begins, the starts come first.

**The round's steps**, in both ways: (1) the faults that begin or end at this round; (2) the views; (3) the
apps' jobs; (4) the orchestrators' and delegators' acts; (5) the
authority's announcements; (6) the market step, with the round's sales of
LPT: to the pool before its buy when the file buys on schedule, otherwise
at the file's stated price ("Operators that act on their cash"); (7) the round ends. A drain round runs steps 1 and 6 only.

**Strategies.** A strategy is a name; its options are keys of the entry
that no other strategy takes, each required with it (`UNKNOWN_FIELD` on
another strategy, `SCENARIO_UNREADABLE` missing), but for a delegator's
choices, which several of its strategies take, each with a default
("A delegator's choices"). It decides only from the
view and its draws. The view gives, per node, beside its offers, last
ended round's fees and its stake: `fees_by_round_micro_usdc`, its fees in
each ended round of the run, oldest first; `stake_due_wei`, its stake once every
move made so far has counted (transfers arrived, bonds and unbonds
counting); `claimable_rounds`, the earning chain rounds it may claim now
(fees and stake above zero, in R-12's window under the reward delay in
force for the round, not claimed); `claimed_rounds`; and
`scores_by_round_millionths`, its score in each ended round of the run,
oldest first, as the record read it at the round's end (10^6 in a file
without validators), which both ways take from the record. A delegator's
`me` holds `bonds_wei`, its bond staying at each node, and `parts_due`,
each node's claimed rounds whose part is above zero and not withdrawn.
Every participant sees the same view in the same round, read once.

An orchestrator's `strategy` is `hold` (the default: it does nothing),
`claim_due`: each round, one `claim` of its own node for every round in
its `claimable_rounds`, oldest first, or one of the strategies that act
below, each of which also claims as `claim_due` does.

**Orchestrators that act.** An orchestrator entry may also give:

- `may_offer`, a list of offers in the form of `offers`, which it does not
  make when it enters and its strategy may make later; each price on the
  node's face (else `PRICE_NOT_ON_FACE`; the face is still
  `ticket_face_micro_usdc` or the smallest price of `offers`), and no
  capability twice across both lists (else `DUPLICATE_NAME`). Its
  **terms** for a capability are that entry of either list.
- `enter_round`, 1 to `rounds` (default 1; else `SCENARIO_UNREADABLE`):
  the file's round in which its node starts, registers, bonds its own stake
  (`self_stake_lpt`, at least 1 for a node that enters later) and makes its
  `offers`, before any participant sees that round. Before it, the node is
  in no view and no participant acts for it; its round lines show it with
  no fees, stake or offers. A file with apps has a node from round 1, and a
  delegator's `start_on` is one (else `SCENARIO_UNREADABLE`).
- `switch_cost_micro_usdc` (default 0): the operator's assumed cost of
  serving another capability, booked in the round of each switch. A file
  that names one lists it among run.json's `stand_ins`, as an assumption.
  A live run's `stand_ins` also say that each offer's runner is started by
  the simulator's launcher, which wraps the gateway SDK's `register_runner`
  at run time for the offer's app id, price and capacity, and that a node
  advertises each price one micro-USDC below its whole faces.

The view gives each node's `cut_millionths` and `fee_share_millionths` as
they stand: the last set, which counts from the round after (R-24), else
the rulebook's defaults, 0 and 10^6. Live they are read from the contracts
(`cutAt` of the next round, `feeShareOf`); a run without a chain shows the
last the calculator took. An operator's `me` holds `own_by_round`, its own
record: one entry for each file round from the one it entered in to the
current one, oldest first, each with `round`, `served` and
`booked_micro_usdc` by capability (its jobs that succeeded, and what the
apps booked to it), `cost_micro_usdc` (the round line's `cost`, and for the
current round its jobs served at the file's cost) and `switches` (how many).
Operators decide after the round's jobs, so the current round's jobs are in
it. Nothing about another node's capabilities is shown beyond its offers.

The acts of an operator, each a line of `acts.jsonl` with its arguments by
name:

- `register` (no arguments) and `bond` (`node`, `amount_wei`): a node
  entering later, as lp2-stake spells them; the calculator's `register` and
  `bond` steps. Its LPT is granted first, and each app funds an earmark of
  one face toward it, as at the start.
- `set-cut` (`node`, `cut_millionths`) and `set-fee-share` (`node`,
  `kept_millionths`), as lp2-stake spells them, each counting from the next
  round (R-24); refused with the contract's code (`CUT_OUT_OF_RANGE`, ...).
  The calculator's `set_cut` and `set_fee_share`. Live, each is read back:
  its event's value and round, and `cutAt` or `feeShareOf` for that round,
  must be the act's, else the run stops `INCOMPLETE`. A round line's `kept`
  is the node's half of its fees, whatever its fee share: the share moves
  part of that half to its holders, which `FeeSettled` does not show.
- `offer` (`capability`, `price_micro_usdc`, `capacity`) and
  `withdraw-offer` (`capability`): the simulator's own, no rule and no
  ledger step. An offer is refused `PRICE_NOT_ON_FACE` when its price is
  not 1 to 100 whole faces of its node (a change of face is a restart of
  the node, which nothing here does), `ALREADY_OFFERED` for a capability
  the node offers; a withdrawal `NOT_OFFERED` for one it does not. A
  change of price is a `withdraw-offer` and an `offer` of the same
  capability in one round. Live, an offer is a runner that registers with
  its node by heartbeat, through the runner example's own registration in
  the pinned gateway SDK, with the capability as its app id, its price
  less one and its capacity; a withdrawal stops that runner with SIGINT,
  and the example unregisters as it stops. The node still redeems the
  tickets of a runner that has gone. Once a round's acts on offers are
  done, the run waits until the on-chain directory lists exactly the offers
  in force and every app's Builder Core has read them (the run has each
  read the directory), so changed offers first enter app views in the next
  round and no job goes to an offer that has gone. A live round's work stays in its
  chain round: a node's entry, a job about to be sent, or the round's acts
  done once that chain round has ended, a reward cut or fee share that
  counts from any round but the next, or a round's end first read once
  the next has also ended, stops the run, naming it.

A **switch** is serving another capability: in one round, each capability
a node withdrew and did not offer again, paired in the record's order with
each capability it offered and did not withdraw in that round. It costs the
node's `switch_cost_micro_usdc`, booked once, in that round, as part of its
`cost`. An offer alone adds a capability; a withdrawal alone drops one;
withdrawing every offer is leaving: the registry has no way out
(`IRegistry`), so a node that has left stays registered with its stake.

**A node's address.** Apps find nodes from the chain: a node publishes its
address on the Registry (R-01, `setServiceURI` from its operator key), and
an app is shown the offers of a node whose address is published and of no
other. A node publishes once it has an offer in force and clears its
address (sets it empty) once it has none: the starting nodes at setup,
with no line, as their registration has none; a node entering later in
its round, after its offers; a node whose acts of a round leave it no
offer (leaving), in that round, after them. Neither is decided by a
strategy, and a node stopped by a fault keeps its address. Each is a line
of `acts.jsonl` after the acts that caused it:
`{"round":r,"who":<node>,"act":"publish","uri":u,"block":b,"seen_round":s,"outcome":"succeeded"}`
and the same without `uri` for `"act":"clear"`. `uri` is the address
published, `block` the block its receipt was mined in, and `seen_round` the
file round by which the on-chain directory and every app showed the
change, which is the line's own round, or the run stops. A round has two
such steps: its entries, made visible before the apps decide, so an
entering node is a candidate for the round's jobs; and the operators' acts
on offers, after the jobs, so a node leaves on what the round's jobs
paid it. Live, each step's publications and clears are sent together, and
everything the step waits on (the directory's addresses, the directory's
offers and every app's view) shares one deadline, 60 s from the step's
start; the Registry's listing is then walked once to check that it holds
the published nodes. A run without a chain publishes and
clears at the same moments, with `uri` and `block` null, seen at once; in
a live run's record every line has a block, and in one without a chain
none. The starting nodes' publications at setup have no line, as their
registration has none: a live run prints the block they were mined by on
its console. Neither is a ledger step.

**Order in a round.** Nodes entering in the round enter; the apps decide
and their jobs are done; then orchestrators, then delegators decide, from
the view of the round's start, and their acts are done, each participant's
in its order; then the round ends.

Each strategy that acts, with its options, required with it and taken by
no other (`UNKNOWN_FIELD` on another, `SCENARIO_UNREADABLE` missing):

- `undercut`, no options: moves each price it offers by one face toward
  where it earns more. For each capability it offers, in byte order: when
  it served none of the capability's jobs this round and another node
  offers it at or below its price, it lowers its price by one face, while
  the price stays at or above the fewest whole faces above its cost of a job;
  when it served some and every other node offering the capability asks
  more than its price and one face, it raises its price by one face, to at
  most 100 faces. A change is a `withdraw-offer` and an `offer` at the same
  capacity. With no other node offering the capability it holds its price.
- `switch_capability`, option `patience_rounds` (1 or more): serves one
  capability at a time, c, the first it offers in byte order. A capability
  x of its terms that it does not offer now pays better in an ended round
  when some other node whose offers are x alone settled more fees in that
  round than this node did, by more than its `switch_cost_micro_usdc`.
  When one has paid better in each of the last `patience_rounds` ended
  rounds, and none of its own last `patience_rounds` rounds before this one holds a switch (it
  has at least that many since it entered), it withdraws c and offers x at
  its terms. Of several, the one whose best such node settled most in the
  last ended round, of equal fees the name first in byte order.
- `draw_stake`, option `step_millionths` (1 to 10^6): with f its fees last
  ended round over all nodes' and s its stake now over all nodes' (nothing
  when either total is 0), compared by cross-multiplication: when f > s
  its reward is capped by its stake (R-08), so it gives its holders more,
  setting its fee share and its reward cut each `step_millionths` lower,
  not below 0, each only when above 0; when f < s more stake earns it
  nothing, so it keeps more, setting its reward cut `step_millionths`
  higher, to at most 10^6, when below it. The fee share first.
- `set_terms`, options `reward_cut_millionths` and `fee_kept_millionths`
  (each 0 to 10^6): holds those terms, setting its reward cut and its fee
  share, the fee share first, each when the one as it stands differs, so in
  its first round, counting from the next (R-24).
- `flip_terms`, option `flip_rounds` (1 or more): in turns of `flip_rounds`
  file rounds it gives its holders everything, then keeps everything: in
  rounds 1 to `flip_rounds` its reward cut and fee share are 0, in the
  next `flip_rounds` both are 10^6, and so on. In each round it sets each
  whose value as it stands differs, the fee share first; each counts from
  the next round (R-24). With `flip_rounds` at least `rounds` it never
  keeps: the terms it first offered, held.
- `claim_after_clean_round`, no options: claims as `claim_due` does, but
  only in a round whose last ended round sent its node at least one job
  and saw none fail (`jobs_sent_by_round`, `jobs_failed_by_round`), where
  an `honest` validator votes 10^6; otherwise nothing. A round it never
  gets to claim within its window is never minted.
- `leave_when_unpaid`, options `unpaid_rounds` (1 or more) and
  `least_fees_micro_usdc`: when it has offers and in each of its last
  `unpaid_rounds` own rounds, the current one included, what the apps
  booked to it came to less than `least_fees_micro_usdc`, it withdraws
  every offer, in byte order. With `enter_round` it enters and leaves.

The live way decides from fees the chain settled, which mostly settle in
the round after their jobs; a run without a chain settles them in the
round of the jobs. So `switch_capability` and `draw_stake`, which read the
nodes' fees, may act a round later live than fast; `undercut` and
`leave_when_unpaid` read offers and the operator's own record, which both
ways give alike.

**Operators that act on their cash.** An orchestrator entry, of any
strategy, may give `cash_micro_usdc` (0 or more; not a whole number:
`SCENARIO_UNREADABLE`): its operator's working capital at the start.
Without it no cash is kept. Cash is the simulator's own bookkeeping, not a
rule: the cash at a round's end, `held`, is the cash at the end of the
round before (`cash_micro_usdc` before its first round), plus what it
received, less its `cost`, plus its sales.

- **Received** is only the USDC the ledger pays its payout in the round's
  redemptions: its node's half less any fee-share pot (R-03, R-24), the
  ledger's `paid_micro_usdc`, not `kept`. A fee pot, LPT it has not sold
  and unbonded LPT still in its wait (R-15) are not cash.
- A run without a chain settles a ticket in its job's round, so cash is
  never better than the chain would allow under that assumption. Costs are
  `cost`, paid in the round of the jobs. Both are stand-ins, listed in
  run.json's `stand_ins` with the working capital and the stated price,
  each only when the file sets it.

A strategy for it, `leave_when_short`, needs `cash_micro_usdc`
(`SCENARIO_UNREADABLE` without it), its option `cover_rounds` (1 to 840;
missing or 0: `SCENARIO_UNREADABLE`; on another strategy: `UNKNOWN_FIELD`),
and a way to sell its LPT: to the test pool when `[buyback]` has `buys =
"on_schedule"`, and otherwise at the file's top-level
`lpt_price_micro_usdc` (1 or more, micro-USDC per whole LPT, no default).
The price is `SCENARIO_UNREADABLE` when missing with such an operator and
no pool on schedule, when given beside the pool, and when given with no
such operator.

From the view it reads its own node's offers and `claimable_rounds`; its
`me` holds, beside `own_by_round`, only its own records:
`cash_micro_usdc`, its cash at the round's start (the last round line's
`held`); `loss_micro_usdc`, its `cost` less what it received in its last
ended round, at least 0; `lpt_wei`, the LPT it holds unsold (the last
round line's); and, as a holder's, `bonds_wei`, its bond staying at each
node, `parts_due`, and `withdrawable_wei`, the unbonded LPT it may withdraw
now. It reads no rule's parameter and nothing of the pool, so it runs
unchanged under any rule set. Each round:

1. it claims as `claim_due` does, withdraws its parts due as `follow_fees`
   does, and, when `withdrawable_wei` is above 0, takes
   `withdraw-unbonded`; reason `due`;
2. it sells every whole LPT of `lpt_wei`, if there is at least one; reason
   `holds_lpt`. The sale is made at the market step, so LPT withdrawn in a
   round is sold in the next;
3. it is short when `cash_micro_usdc < cover_rounds x loss_micro_usdc`.
   Then it withdraws every offer, in byte order, and unbonds its whole
   bond staying at its node, if above 0; reason `short`. Otherwise it
   stays, which is no act.

Once it has left it never offers again, but it still claims, withdraws and
sells. It never sets its reward cut or fee share, and never changes a
price. It decides after the round's jobs are served, so under a steady
loss *l* its `held` stays at 0 or above with `cover_rounds = 2` only when
it starts with at least 2*l*: otherwise `held` goes below 0, an
accounting deficit of costs paid beyond its cash, recorded as it is.

A **sale** is of whole LPT, made at the market step after the round's
trader trades, in the file's order of operators. At the stated price it
is a line of its own, made after the buy:
`{"round":r,"who":<node>,"act":"sell","lpt_wei":w,"price_micro_usdc":p,"outcome":"succeeded","usdc_out_micro_usdc":u,"reason":"holds_lpt"}`,
where `u` is floor(`w` x `p` / 10^18); it is no pool trade and no ledger
step. With buys on schedule it is the trader's `swap` with `lpt_wei`, made
before the buy and priced by the calculator's buyback case, its line a
trader's `swap` line followed by `"reason":"holds_lpt"`:
`{"round":r,"who":<node>,"act":"swap","lpt_wei":w,"chain_round":c,"time":t,"block":null,"index":null,"outcome":"succeeded","usdc_out_micro_usdc":u,"reason":"holds_lpt"}`.
Either way, a sale that would receive nothing stops the run `INCOMPLETE`,
and a drain round sells nothing. Every other act of `leave_when_short` ends with
`"reason"`, after what it carries; no other strategy's act has one. A run
without a chain takes `unbond` and `withdraw-unbonded` as the calculator's
ledger steps: an unbond counts from the next round, and its LPT is
withdrawable from the round of the unbond plus the unbonding period
(R-15).

In the record, a node whose entry gives `cash_micro_usdc` has `cash` as
the last key of its node in every round line:
`{"received":int,"sold_wei":str,"sales":int,"held":int,"lpt_wei":str}`:
what it received in the round, the LPT its sale lines of the round sold
and what they brought (a `sell`'s or a sale's `swap`'s
`usdc_out_micro_usdc`), its cash at the round's end, and its LPT on hand,
its account's LPT in the ledger less all it has sold. A node whose entry
gives none has no `cash`. A file that sets none of these keys gives the
same `acts.jsonl` and `rounds.jsonl` as before.

The reader refuses a `held` that is not the last `held` plus `received`,
less `cost`, plus `sales`; `sales` or `sold_wei` that are not the sums of
the node's sale lines of the round; a `sell` line whose LPT is not whole
or whose `usdc_out_micro_usdc` is not floor(`lpt_wei` x price / 10^18), or
at another price than the file's; a sale to the pool (`swap`) that did not
succeed, whose LPT is not whole, that receives no USDC, that has a block
or an index, or whose chain round and time are not those of its round's
buy, the market step it is made at; a sale that is not a `swap` of LPT
in a file that buys on schedule, or not a `sell` in another; a `reason`
or a sale on the act of an operator that is not `leave_when_short`; an
act of a `leave_when_short` operator without the reason it is taken for
(`claim`, `withdraw-parts` and `withdraw-unbonded` `due`, `sell` and a
sale's `swap` `holds_lpt`,
`withdraw-offer` and `unbond` `short`); and a sale that is not every whole
LPT the node held at its round's start, once, in a round of the file the
record holds, never a drain round (`INCOMPLETE`, the record does not hold together). Reconciliation is
`CALCULATOR_DIFFERS` when `received` is not what the ledger's replay of
the record pays the node's payout that round, `lpt_wei` not the
replay's balance of its account less its sales to then, or, with buys on
schedule, a sale's `usdc_out_micro_usdc` not what the buyback case gives
it (the buy after it is held to the case as every buy is).

A live run refuses a file that sets `cash_micro_usdc` or
`lpt_price_micro_usdc`, `SCENARIO_UNREADABLE`, before it fetches or builds
anything: live cash would be a round behind the fast way's, so an operator
would leave a round apart in the two ways, and their jobs would differ
from then on. `formats/operator-cash.toml` is the worked example, at a
stated price, and `formats/operator-cash-market.toml` its staked case
selling to the test pool; `formats/wrong/live/` holds the file the reader
takes and a live run refuses.

A delegator's `strategy` is one of:

- `hold`: it does nothing; its starting bond stays.
- `follow_fees`, option `fee_rounds` (1 or more): first, for each node in
  byte order of its name with rounds in `parts_due`, one `withdraw-parts`
  naming them, oldest first. Then a node's fees are its fees summed over
  the last `fee_rounds` ended rounds, or over all the ended rounds there
  are when fewer. With F the nodes' fees together and S their
  `stake_due_wei` together, and nothing more when either is 0: each node's
  target is floor(fees × S / F) and its gap the target less its stake due. The
  destination is the node of largest gap, of equal gaps the name first in
  byte order; when that gap is not above 0 nothing moves. From each other
  node whose gap is below 0, in byte order, where its bond b is above 0, it
  transfers floor(b × min(−gap, the destination's gap) / that node's stake
  due), floored to whole LPT, when that is not 0. So it moves stake to
  where a staked LPT earns more: a node whose fee share is above its
  stake share is capped by its stake, and every LPT there earns the most
  any can (R-08). Each holder moves its own share of the excess, so a
  crowd that sees one view and moves at once takes at most the excess, and
  stake due counts what is in flight, so a move is not repeated while it
  travels. It reads fees and stake, not the nodes' reward cuts. A node
  redeems its tickets in batches, so the fees settled in one round are
  lumpy: a round's jobs settle in that round or the next (a ticket is
  redeemed no sooner than 40 blocks after its parameters, in a 50-block
  round), so `fee_rounds = 2` sums each round's demand whole but at its
  edges, where 1 follows the batching.
- `wander`, option `chance_millionths` (0 to 10^6): the same
  `withdraw-parts`; then, when draw `wander` mod 10^6 is below its chance,
  it transfers its whole bond staying at the node where it has most (of
  equal bonds the name first in byte order) to one of the other nodes: of
  them in byte order, the one at draw `wander/to` mod their number.

- `follow_yield`, option `yield_rounds` (1 or more): `follow_fees`, with each
  node's fees weighed as its holders would be paid for them: over the last
  `yield_rounds` ended rounds (all there are, when fewer), each round's
  fees times its score of that round (`scores_by_round_millionths`),
  summed, times 10^6 less its reward cut as it stands. The targets, gaps,
  transfers and `withdraw-parts` are `follow_fees`' with those weights in
  place of fees. So stake leaves a node scored down or keeping its whole
  reward. At every score 10^6 and every cut 0 it moves as `follow_fees`
  does. It reads no fee share: what a holder gets in USDC is not weighed
  against LPT.

**A delegator's choices.** `follow_fees` and `follow_yield` may also give
four keys, and `wander` the first two; `hold` takes none, and a key a strategy
does not take is `UNKNOWN_FIELD`. A file that gives none moves as before.

| Key | Values | Default |
|---|---|---|
| `look_every_rounds` | whole, 1 or more (else `SCENARIO_UNREADABLE`) | 1 |
| `look_offset_rounds` | whole, 0 or more (else `SCENARIO_UNREADABLE`) | 0 |
| `least_gain_millionths` | whole, 0 or more | 0 |
| `placing` | `"largest_gap"` or `"spread"` (else `UNKNOWN_NAME`) | `"largest_gap"` |

- **Looking.** Member i of its entry (1 to `count`; an entry without
  `count` is member 1) with `look_every_rounds = n` and
  `look_offset_rounds = o` acts only in the file's rounds r with
  (r − 1) mod n = (o + i − 1) mod n. In another round it does nothing at
  all, not even `withdraw-parts`, and takes no draw: its parts wait for
  its next look, since a part never expires. With `count = 7`, n = 7 and
  o = 0, member 1 looks in rounds 1, 8, 15, member 2 in 2, 9, 16, and so
  on: one member a round. The offset moves the whole entry on by o rounds,
  its members still in consecutive rounds mod n (an entry whose offset is
  near a cycle's end goes on at its start), so entries that look seldom can
  look in different rounds: with n = 420, `count = 7` and o = 210, members
  1 to 7 look in rounds 211 to 217, once each in a year of 420 rounds, and
  an entry beside it with o = 0 in rounds 1 to 7 (`staggered-looks.toml`).
  At o = 0 it is the rule without an offset, so a file that gives none
  looks as before.
- **Least gain.** With w the weights it moves by (fees for `follow_fees`,
  paid fees for `follow_yield`) and d each node's stake due, a move from
  node f to node t is made only when t pays at least
  `least_gain_millionths` more per staked LPT than f:
  w[t] × d[f] × 10^6 ≥ w[f] × d[t] × (10^6 + least gain). At 0 every move
  passes (t's gap above 0 and f's below give w[t] × d[f] > w[f] × d[t]). A
  destination of gap above 0 with no stake due passes any least gain, as
  does any destination against a source of weight 0. Under `largest_gap` a
  pair that fails does not move, even when another destination would pass.
- **Placing.** `largest_gap` is the move above: to the one node of largest
  gap. `spread`: with E the sizes of the gaps below 0 summed, from each
  node f of gap below 0 where it has a bond b, in byte order, to each node
  t of gap above 0, in byte order, floor(b × (−gap f) × gap t / (d[f] × E)),
  floored to whole LPT, when not 0 and the pair passes least gain. What is
  left over stays at f. The targets are floored, so the gaps above 0 sum
  to at most E: summed over every holder at f (whose bonds are at most
  d[f]) and over every f, what enters t is at most its gap and what leaves
  f at most its excess. A crowd that looks together never overshoots,
  where under `largest_gap` several sources may each send the one node its
  gap.

Worked numbers (`follow_fees`, stake due in LPT): a 600, b 300, c 100
(S = 1,000); fees a 30, b 40, c 30 (F = 100). Targets 300, 400, 300; gaps
a −300, b +100, c +200; E = 300. A holder of 60 LPT on a: `largest_gap`
sends 60 × min(300, 200) / 600 = 20 LPT to c; `spread` sends
60 × 300 × 100 / (600 × 300) = 10 to b and 20 to c, 30 in all. A staked LPT
pays 30 / 600 = 0.05 at a, 0.133 at b and 0.3 at c: at
`least_gain_millionths = 500000` (half as much again) both pass; at
2000000 (three times) b fails, 0.133 < 0.15, and only c's 20 moves.
`../weekly-fifth.toml` writes all but the offset: a fifth of all stake
bonded at the start in seven holders that each look once in seven rounds
and spread.

**Owners.** An entry of `[[orchestrators]]`, `[[apps]]` or `[[delegators]]`
may give `owner`, a name (not empty, holding no `/`, else
`SCENARIO_UNREADABLE`): the actor whose accounts it is among. Every member
of a counted entry has its entry's owner. It ties accounts together for
the report and for nothing else: it is in no participant's view, and the
participants decide from the file with every owner taken out, so no
strategy can read one, its own or another's. A file run with its owners
and without them gives the same record but `scenario.toml`. It adds no
field to the record: the report reads it from `scenario.toml`.

**Validators.** A validator is a role of an orchestrator entry, named by
its key `validator`, apart from its `strategy`, which still decides its
acts on stake. An entry with the key opts in (`opt-in`, R-13) in the
file's round 1, the first in which its starting bond counts, and an opt-in
seats it when it can, so it is a member from round 2; an entry without it
never opts in. A validator whose node is down (`[[faults]]`) makes no
opt-in and no vote in its down rounds, and its standing votes stand; an
opt-in due in one of them is made, late, in the round the node is back,
the round its line in `acts.jsonl` carries. The size of the set is `[deployment]`'s
`validator_set_size`; a validator left unseated is recorded, in the round
lines' `members`, and is no error. Each round, before any act on stake, a
validator that is a member of the round (`me.member`) decides its votes by
its strategy, and sends one `vote` for each node, in byte order of name,
whose score by its strategy differs from its own standing vote on it
(`me.votes`, its own record of the votes it has cast; none counts as 10^6,
R-11), so acts stay few. Every node is scored alike, the validator's own
included. A round's votes come before its claims, so a claim reads the
score its round's votes set. A strategy is one of:

- `honest`: for each node with at least one job sent in the last ended
  round, floor(served × 10^6 / sent); a node with no jobs that round keeps
  its standing vote.
- `absent`: it opts in and never votes.
- `late`, option `late_rounds` (1 or more): what `honest` would have voted
  `late_rounds` rounds earlier, from that round's observation; nothing
  while the run has not had that many ended rounds before the last.
- `colluding`, option `validator_group` (a name, `""` when not given): 10^6
  for every node of its group, the file's colluding validators of the same
  `validator_group`, itself included, and 0 for every other node.

What a validator observes is the simulator's assumption, not a rule of the
network, and `run.json` lists it among the stand-ins: per node, in each
ended round of the run, oldest first, `jobs_sent_by_round`, the jobs the
apps sent it, and `jobs_failed_by_round`, how many of them failed, as
the apps recorded them: refused when asked, or failed after payment. A job
the node refused `no_capacity`, before payment, is sent but not failed: a
validator scores the service a node took on, and where to send what a full
node cannot take is the app's choice. It sees nothing else of the jobs: no
prices paid, no app.

Round 3 of `votes.jsonl` by hand. In round 2 studio sent fornax 4 jobs and
1 failed, so atlas (honest) votes floor(3 × 10^6 / 4) = 750,000; cygnus
(late, 1 round) votes what honest voted in round 2, for round 1, where
all 4 failed: 0; borealis (absent) has no vote, which counts as 10^6;
draco and eridanus (colluding, group `ring`) voted 0 for fornax in round 2
and send nothing, their vote standing. Fornax's median of 0, 0, 0,
750,000 and 10^6 is 0, the round's score, and its claim in round 3 of
chain round 10 reads 0 and is paid 0. Atlas served both its jobs: atlas
sends no vote on it (10^6 is its standing), the colluders' 0s stand, and
its median of 0, 0, 10^6, 10^6 and 10^6 is 10^6. `../check` recomputes
every vote from the strategies and every median from the calculator.

**A node that serves badly.** An orchestrator entry's `fail_millionths`
(0 to 10^6, default 0) is the share of the jobs sent to it that fail: its
job i of the file's round (counted from 1, in the order they are sent)
fails when the draw of the node's name, the round and purpose `fail/<i>`,
mod 10^6, is below it. A failed job has been paid: live, the run's own
launcher around the unchanged runner example (`../hello.py`) answers a job
whose body says `"fail": true` with HTTP 500 and `{"error": "failed by the
simulator after the node received the payment"}`. The pinned node calls
the runner only after it has received and charged the payment
(`proxyPaidSingleShot`), and passes that answer through. Its ticket settles
as any other's. Booking takes that answer, exactly, as evidence of
receipt ("Booking"), so the job is refused `runner_error` and books its
price. Without a chain, its tickets are redeemed, it books its price and
it is refused `runner_error`. `run.json`
lists each such node among the stand-ins.

**Acts on stake and rewards.** A line of `acts.jsonl` for a delegator's or
an orchestrator's act on stake spells it as `lp2-stake` does and gives its arguments by
name: `bond`, `unbond` and `rebond` a `node` and an `amount_wei`;
`transfer` `from`, `to` and `amount_wei`; `withdraw-unbonded` none;
`withdraw-parts` and `withdraw-fees` a `node` and `earned_rounds`;
`claim` a `node` and an `earned_round`; the validator role's `opt-in` a
`node`, its own, and `vote` a `node`, its own, a `target` and a `score`
(R-11). Nodes by name, wei as decimal
strings, rounds as chain rounds.
An announcement's line is
`{"round":r,"who":"G","act":"announce","group":"fee","values":[...],"counts_from_round":r+7,"outcome":...}`,
its group as `lp2-params` spells it (`code` when refused). A trader's line
is `swap` with `usdc_micro_usdc` or `lpt_wei`, or `mint` with both, then
where it was mined, `chain_round`, `time` (the block's), `block` and
`index` (null without blocks), its `outcome`, and for a swap what it
received, `lpt_out_wei` or `usdc_out_micro_usdc`. Then `outcome`; a refused act carries
`code`, the contract's own refusal code (`AMOUNT_TOO_LARGE`,
`CLAIM_TOO_EARLY`, `NOT_VALIDATOR`, `SCORE_OUT_OF_RANGE`, ...), whether the act was refused when asked or when
mined, or the raw revert data (`0x` when empty) when the contracts declare
no code for it. One failure is not a refusal: a mined act whose
transaction ran out of gas, with no revert data, stops the run
`INCOMPLETE`, naming the act. A `claim` that succeeded carries `minted_wei`,
what it minted (`Claimed`: paid), and `score`, the score it was paid at
(`Claimed`: score; a record from before scores has none, every score being
10^6), and a `withdraw-parts` `received_wei`, read from its transaction.
Without a chain, an opt-in and a vote are steps of the calculator's
`validators` case and a claim reads that case's score. A record made so is
checked against that case alone: its votes are replayed, and every member,
score, claim's score and pay they give must be the record's, but there is
no second account of what was voted, so a vote line taken out that moves
no median is not found. Live, the chain's own `Voted` events are that
second account (`run.json`'s `voted`).

**The round line.** Fees and stake are read, never summed from the acts.
`kept`, `eligible_wei` and `capped_wei` are the calculator's for those fees
and that stake (R-03, R-05, R-08, R-09, R-19). `cost` is jobs served times
the file's `cost_micro_usdc`, an assumption. `carried_micro_usdc` is what was
booked and not yet settled. Each node's `fee_share_millionths` and
`stake_share_millionths` are its fees and its stake over the round's, in
millionths, floored, as the explorer computes them, null when the total
is 0; its `minted_wei` is what the claims run in this chain round for it
minted, read from the chain; its `tickets_micro_usdc` is the tickets
settled for it in this chain round, `{gross: count}` (each `FeeSettled`
live; each redeem that paid, in a world with no chain), which add up to
its `fees`. Each node's `offers` are those in force once the round's acts are done, by
capability in byte order, each `{price_micro_usdc, capacity}` (live, read
from the on-chain directory's listing at the round's end; {} before it
enters and after it leaves), and its `switches` the round's, each
`{from, to}`; its `cost` includes each switch at its
`switch_cost_micro_usdc`. A record from before them has neither key in
any round and no `offer` or `withdraw-offer`; any other record has both
for every node of every round, and the reader refuses one that does not.
The record's reader refuses a record whose offers in a round are not the
file's, from each node's `enter_round`, with every `offer` and
`withdraw-offer` that succeeded applied in the record's order.
`kept` is split ticket by ticket, as R-03 floors each ticket's
node amount: at a fee cut of 600,002, two tickets of 250,000 keep 150,000
each, 300,000, where one split of their 500,000 would keep 300,001. `capped_wei` is what the stake cap and rounding
leave of the nodes' part, not the round's never-minted amount.
With buys on schedule a round line
also holds `market`, the round's market step: the pool's reserves after it
(`usdc_micro_usdc`, `lpt_wei`) and its spot price, `spot_micro_usdc` per
whole LPT, floored; the `buy`'s `twap_x112`, `usdc_in_micro_usdc`,
`lpt_out_wei` and `burned_wei`, or null; the buy's `refused` code with
R-16's `args`, or null; the poke's `poke_refused`, or null; and
`held_micro_usdc`, the network's USDC held after the buy (live, the
Broker's `networkHeld()` at the buy's block, less any ticket settled later
in that block). Live these are read from the chain; without one they are the calculator's case and its
reserves after each step.
`eligible_wei` is the node's reward at a score of 10^6.
In a file with validators each node also has `score`, its score as read
at the round's end (live from Scores' `scoreOf` at the round's last block;
without a chain, the calculator's `validators` case after the round's
acts), and the line ends with `members`, the round's members by name in
byte order, and `validator_pay`: R-10's two amounts for the round,
`validators_wei` and `treasury_wei`, and `paid_wei`, each member's pay by
its stake at the round's start (R-14), read live from the round's
`RoundSharesMinted` and `ValidatorPaid` once the keeper has minted them,
and the calculator's without a chain. What the division leaves goes to the
treasury beside its own amount.
A file with validators has this section in every round line, and a file
without them in none; the reader refuses a record that differs, and its
outcome is `INCOMPLETE`. A record from before validators reads as before.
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
the node the route named, or null when no node offers the capability. A
round line's `unserved` counts an app's jobs of the round that did not
succeed; a job refused is unserved unless its route sends it again.

**Booking.** `booked_micro_usdc` is the price when the node accepted the
job's payment, and 0 when it did not: a job that succeeded, or one that
failed after the node took its payment, books its price. Live, a job books
its price only on evidence that the node received the payment: it
succeeded with a payment signed (`payment_sent`), or it failed with the
node's own answer from after it received the payment, the 404 `{"error":
"session ended during payment"}`, or the simulator's own launcher's
failure of a job, HTTP 500 with `{"error": "failed by the simulator after
the node received the payment"}` ("A node that serves badly"). The pinned node (its
`orchestrator/payment.go`, `proxyPaidSingleShot` and `paidReceipt`, and
`http.go`) gives its answers as `{"error": <text>}`, and these, with a
payment signed, book 0, because it gives them before it receives the
payment (`payment.Receive`):

- its capacity refusal, recorded `no_capacity`: HTTP 503 with `runner at
  capacity`, `session capacity reached` or `server busy`, from its
  admission of the request and its reservation of a runner slot; Builder
  Core reports it as `refused`. Its log then shows a `challenge` for the
  job and no `receive`;
- its other refusals before receipt, recorded with Builder Core's failure
  kind: 403 `payment challenge not found` and `invalid segment
  credentials`, from reading the challenge; 404 `runner unavailable`, 409
  `app registration changed; request a new payment challenge` and `session
  already exists or invalid`, 503 `runner price unavailable`, from its
  reservation; 409 `runner price changed; request a new payment
  challenge`; and `payment.Receive`'s own refusals, 404 `payment challenge
  not found` and 403 `invalid payment`.

Builder Core's own `no_offering`, `no_capacity` and `not_provisioned` come
before any runner is called, so nothing is signed, and book 0, as does any
failure with no payment signed. Every other failure after a signed payment
is unresolved: neither its answer nor its absence shows whether the node
received the payment (a runner's error, a timeout, an answer not listed
here). It is recorded `payment_unresolved`, books 0, and does not count as
the app's last payment for `stay_with_last`. At reconciliation, where the
node had in fact received it, its ticket settles with nothing booked
against it, and the run ends `SETTLED_OVER_BOOKED`, naming the app and
node, so the record never claims a payment the evidence did not show. The
record's reader refuses a job line refused `no_offering`, `no_capacity` or
`not_provisioned` that books more than 0. A run without a chain books a
job's price when the calculator paid any of its tickets.

**run.json.** `way`, `seed`, `rounds`, `first_chain_round`, `started_utc`;
`pins`, the commit of each part that ran; `rulebook` and `deployment`;
each node's face and advertised prices; each participant's route or
strategy; the stand-ins and changed parameters; each participant's
account; `explorer`, what the explorer showed: the block its index
reached beside the chain's last block, the name it shows for each account
it lists, and for each chain round each node's fees, stake, eligible
reward, fee share and stake share and the round's capped amount; `warnings`, below; `buyback`, null when no buy ran (a
record from before it has no key), else the pool's seed (`pool_usdc_micro_usdc`, `pool_lpt_wei`), the
run's `split_millionths` of what is bought (`burn`, `treasury`, `validator`), the network's USDC
the Broker held before and after (`held_before_micro_usdc`, `held_after_micro_usdc`), and each `step`
(`seed`, `poke`, `buy`) with its `chain_round`, its block's `time`, its `refused` code and arguments or
null, and for a buy that took effect `bought`, the `Bought` event's `usdc_in_micro_usdc`,
`lpt_out_wei`, `burned_wei`, `max_in_micro_usdc` and `twap_x112`, and last `credited` where the
buyback's cuts say (above); with buys on schedule, every
step, the seed and the poke at setup, then each buy and each poke after a refused one, also holds its
file `round` (null at setup and in the round after the last), `block` and transaction `index` (null
without blocks), and a buy `tickets_before`, the tickets settled in its chain round at an earlier block
and index, `{gross: count}`: the calculator's case places those before the buy and the round's other
tickets after it, each at the chain round it settled in, so the cut in force is that round's (record.py,
`market_steps`); a changed parameter of `[[announcements]]` is one entry per name it gives, with
`announced_chain_round` added, and is not a stand-in; in a file with validators, after
`buyback`, `voted`: live, every vote Scores took over the run, read from its `Voted` events and not from
what the run logged, each as `chain_round`, `node`, `target` and `score`, as
`{"chain_round":10,"node":"atlas","target":"fornax","score":333333}`; null without a chain; `faults`, with `[[faults]]` only
(a record of a file without them has no key), one entry per fault in the file's order: a node's
`service`, `node`, `from_round`, `back_round`, `stopped_chain_round`, `started_chain_round`,
`stopped_block` and `started_block` (null without blocks), `candidates` (unredeemed at the stop),
`dropped` (the candidates' signatures settled by the stop block), `cohort` (each ticket's `app`,
`sig`, `face_micro_usdc`, `created_chain_round`, `state`, `settled_block` and `settled_by`, `node`
or `run`, null when unsettled) and `by_state` (micro-USDC by state and app); the keeper's
`service`, `from_round`, `stopped_chain_round`, `stopped_block`, `started_block`, and measured,
`length_blocks` (to the next round's start) and `late_blocks` (that less 50), null without blocks.
The reader refuses a cohort ticket whose state does not follow from its blocks and rounds, one
settled at or before the stop, a ticket in two cohorts, fault lines that are not the file's, and a
job sent to a node in its down rounds; and `outcome`: its `code`, the round
it was found at (null for `RECONCILED`) and what it found.

**Warnings.** `run.json`'s `warnings` is a list of `{code, name, detail}`,
empty when there are none; a record from before it has no key and reads as
`[]`. Both ways write it from the file before round 1 and print each
warning as the run starts, and `report.html` shows each one. A warning
never changes the outcome. Its one code, `REDEMPTION_RATE`, names an app:
for each app and node, at the round where it is highest, the most winning
tickets the file's demand could send that node in a round is above 8. In
each of the file's rounds, a capability's most jobs, base + v of its demand
in force, are times the offer's whole faces, on the node `lowest_price`
names from the starting offers or, for any other route, on every node
offering it with the whole demand (an upper bound: one round's draws may
send every job to one node), summed per app and node. `detail` names the
node, the round and the estimate, says it is a potential load under the
deployment's near-certain odds from the file's starting offers, and that the
unmodified node redeems about 10 tickets a round from one payer and loses
those above it to expiry; on a fast record, that the fast way does not apply
this limit. A strategy that changes a price during a run is not covered.

| Outcome | When |
|---|---|
| `RECONCILED` | None of the four below |
| `SETTLED_OVER_BOOKED` | At a round's end, an app's settled to date on a node exceeds its booked to date |
| `BOOKED_UNSETTLED` | When the drain ends, an app's booked less settled on a node is not the faces of its `lost` cohort tickets there: an `unresolved` cohort ticket, a ticket booked after the restart, or one outside every cohort, that did not settle. A fault's cost is a field, never another outcome |
| `CALCULATOR_DIFFERS` | Live, in a file with validators, a chain round's votes that succeeded in `acts.jsonl` are not the votes `run.json`'s `voted` shows the chain took in it, one more or one fewer; a round line's `kept`, `eligible_wei` or `capped_wei` is not the calculator's for its fees and stake; live, a node's node amounts in `FeeSettled` over the run are not the sum of its `kept` (read from the chain as the run ends: the record holds each ticket's gross, not the chain's split, so `run --reconcile` does not repeat this check, and says so); a claim minted other than the calculator's pay for its earning round's fees and stake at its `score` (its `eligible_wei` at 10^6); an opt-in or a vote refused, or not, other than the calculator's `validators` case for the record's opt-ins, votes and stakes, or with another code, or a round's `members`, a node's `score` or a claim's `score` not that case's, or a round's `validator_pay` not the calculator's for its members and their stakes, or a node's `minted_wei` is not what its claims of the round minted; or the explorer's fees, stake, eligible reward, fee share, stake share or capped amount for that chain round is not the record's; or `run.json`'s buyback split is not the run's, or a buy's purchase or refusal, or the network's USDC held after it, is not the calculator's buyback case for every ticket the record settled, each at the chain round it settled in after the node cut announcements before it, and the chain's steps at their rounds and times, or what was held before less what the buys spent is not what was held after; with buys on schedule, a buy's purchase or refusal, a poke's refusal, a round line's `market` or the network's USDC held at the end is not the calculator's case for the record's trades, tickets and announcements at the chain's places; or, with the record's acts replayed through the calculator's ledger from the file's starting bonds, a round line's `stake_wei` for a node, or a succeeded `withdraw-parts` act's `received_wei`, is not the ledger's (a record with an act the ledger has no step for, or refuses, is not checked this way) |
| `INCOMPLETE` | The run stopped early, a live record of a file with validators has no `voted`, a round line lacks the validator section its file records or holds one its file does not, the explorer's index did not reach the chain's last block, the explorer does not show a node, app or delegator by its name, the file has `[buyback]` and no buy ran, `run.json`'s pool is not the file's, or its buyback steps are not a seed, a poke and a buy that was bought or refused (on schedule: the seed and the poke at setup, then a buy in each round the record holds and one in the chain round after, each followed by a poke exactly when refused), a trade would receive nothing, an announcement was refused, a fault did not happen as written (live: a node never stopped and started again, still listed after the wait, or a keeper round shorter than 50 + `late_blocks` blocks), a job was sent to a down node, a claim names a chain round the record has no line for, or the record does not hold together: a claim succeeded outside its earning round's claim window (the earning round plus the reward delay in force, to 21 rounds after, R-12), or a value the file's `[deployment]` changes is missing from `run.json`'s `changed_parameters` or `stand_ins`. The reader refuses such a record too |

**`RECONCILED` under a candidate** keeps its code and its checks, each made
under the record's rule set, with two more: each buy's `credited`,
`bonded_wei` included, is what the `buy` step of the calculator's ledger
replaying the record credited (else `CALCULATOR_DIFFERS`), and
`run.json`'s `candidate` is the file's (else `INCOMPLETE`). Only that replay
checks a buy's `credited`, so it must reach every buy: a record the reader
takes with an act the ledger has no step for, or refuses, before or among
its buys is `INCOMPLETE` under a candidate, naming how many buys were
checked and the act, where under the rulebook it is not checked this way
and may still reconcile. It shows that the record is what the
candidate's calculator gives for the record's own tickets, acts and buys,
computed twice by two routes through one implementation: step by step as
the run went, and replayed from the record. It catches a record that
lost something and a simulator that booked wrongly. It cannot catch a rule
computed wrongly: only the candidate's cases worked by hand, in
`candidates/<name>/`, can.

**The report.** A run leaves `report.html` in its folder (`../report.py`
says what it shows); it adds no field to the record. A delegator's
**yield** is its LPT reward over the run divided by its average bonded stake, sampled at the start of each
of the file's rounds the record holds, the drain left out: a return in
simulated LPT over the run, not a yearly rate. Its
LPT reward is its parts of the rounds its nodes claimed in the run,
withdrawn or not, from the calculator's ledger replaying the record's
acts on stake (starting bonds the round before the file's first, each
act in the chain round of its file round). Its bonded stake in a round is
its starting bond with the bonds, rebonds and unbonds before that round; a
transfer moves it and it stays bonded.
