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
| `first-loop.toml` | A scenario file whose nodes take their faces from their smallest price |
| `routes.toml` | A scenario file with both routes, one app on each, and an app whose demand steps up at round 3 and stops at round 5 |
| `route-draws.jsonl` | Every route draw `routes.toml`'s `stake_weighted` app takes in round 2, with the point it gives among the nodes' stakes and the node chosen |
| `at-once.toml` | A scenario file whose runner holds each job 3 s, two apps that send at once, and the routes `lowest_price_with_capacity` and `stay_with_last` |
| `at-once-acts.jsonl` | `at-once.toml`'s jobs in rounds 1 and 2 as a run without a chain records them: atlas full, two of clipper's jobs refused `no_capacity` each round, booking 0 |
| `wrong/<CODE>.toml`, `wrong/<CODE>-<what>.toml` | Files the reader refuses, each with the code its name begins with: at least one for each scenario code |
| `wrong/record-booked-no-capacity.jsonl` | A job line the record's reader refuses: a job refused `no_capacity` that books its price |
| `draws.jsonl` | Every draw `first-loop.toml`'s round 2 takes, from the seed, a name, a round and a purpose: the first 8 bytes, big-endian, of SHA-256 of `<seed>/<name>/<round>/<purpose>`, and the jobs it gives |
| `round-2.jsonl` | `first-loop.toml`'s round 2 without `newsroom`, as a run without a chain records it in `rounds.jsonl` and `acts.jsonl`: one line per job, then the round's line |
| `refused.jsonl` | Job lines of `acts.jsonl` that did not succeed: a job paid and then failed, one the node could not take, and demand no node offers |
| `run.json` | A live run's `run.json`: what ran, under what, the explorer's figures for each chain round, and the outcome |
| `moving-stake.toml` | A scenario with `[deployment]`, orchestrator strategies and delegators that move stake: every key below |
| `decisions.json` | One round's view of `moving-stake.toml` and the acts each kind of strategy decides from it, with its draws |
| `stake-acts.jsonl` | Lines of `acts.jsonl` for every act on stake and rewards, succeeded and refused |
| `claim-round.jsonl` | Two rounds of `moving-stake.toml` in `acts.jsonl` and `rounds.jsonl`: the second holds the nodes' claims of the first and what they minted |
| `live-start/` | The first four rounds of a live run of `../stake-follows-fees.toml`, as its run folder, with claims, transfers and withdrawals of parts read from the chain: the record `../check` makes a report of |
| `live-buyback/` | A live run of `../two-apps.toml` with `[buyback]` added, as its run folder: after the drain, the test pool seeded at the file's price and one buy that burned what it bought, read from the chain |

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
1 to 840). R-25 lets the half-life and the buyback values change too; the
simulator does not change them, and refuses them `UNKNOWN_NAME`. No rule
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

**Strategies.** A strategy is a name; its options are keys of the entry
that no other strategy takes, each required with it (`UNKNOWN_FIELD` on
another strategy, `SCENARIO_UNREADABLE` missing). It decides only from the
view and its draws. The view gives, per node, beside its offers, last
ended round's fees and its stake: `fees_by_round_micro_usdc`, its fees in
each ended round of the run, oldest first; `stake_due_wei`, its stake once every
move made so far has counted (transfers arrived, bonds and unbonds
counting); `claimable_rounds`, the earning chain rounds it may claim now
(fees and stake above zero, in R-12's window under the reward delay in
force for the round, not claimed); and `claimed_rounds`. A delegator's
`me` holds `bonds_wei`, its bond staying at each node, and `parts_due`,
each node's claimed rounds whose part is above zero and not withdrawn.
Every participant sees the same view in the same round, read once.

An orchestrator's `strategy` is `hold` (the default: it does nothing) or
`claim_due`: each round, one `claim` of its own node for every round in
its `claimable_rounds`, oldest first.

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

**Acts on stake and rewards.** A line of `acts.jsonl` for a delegator's or
an orchestrator's act on stake spells it as `lp2-stake` does and gives its arguments by
name: `bond`, `unbond` and `rebond` a `node` and an `amount_wei`;
`transfer` `from`, `to` and `amount_wei`; `withdraw-unbonded` none;
`withdraw-parts` and `withdraw-fees` a `node` and `earned_rounds`;
`claim` a `node` and an `earned_round`. Nodes by name, wei as decimal
strings, rounds as chain rounds. Then `outcome`; a refused act carries
`code`, the contract's own refusal code (`AMOUNT_TOO_LARGE`,
`CLAIM_TOO_EARLY`, ...), whether the act was refused when asked or when
mined, or the raw revert data (`0x` when empty) when the contracts declare
no code for it. One failure is not a refusal: a mined act whose
transaction ran out of gas, with no revert data, stops the run
`INCOMPLETE`, naming the act. A `claim` that succeeded carries `minted_wei`,
what it minted (`Claimed`: paid), and a `withdraw-parts` `received_wei`,
read from its transaction.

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
its `fees`. `kept` is split ticket by ticket, as R-03 floors each ticket's
node amount: at a fee cut of 600,002, two tickets of 250,000 keep 150,000
each, 300,000, where one split of their 500,000 would keep 300,001. `capped_wei` is what the stake cap and rounding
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
the node the route named, or null when no node offers the capability. A
round line's `unserved` counts an app's jobs of the round that did not
succeed; a job refused is unserved unless its route sends it again.

**Booking.** `booked_micro_usdc` is the price when the node accepted the
job's payment, and 0 when it did not: a job that succeeded, or one that
failed after the node took its payment, books its price. Live, a job books
its price only on evidence that the node received the payment: it
succeeded with a payment signed (`payment_sent`), or it failed with the
node's own answer from after it received the payment, the 404 `{"error":
"session ended during payment"}`. The pinned node (its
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
reward, fee share and stake share and the round's capped amount; `buyback`, null when no buy ran (a
record from before it has no key), else the pool's seed (`pool_usdc_micro_usdc`, `pool_lpt_wei`), the
deployment's `split_millionths` of what is bought (`burn`, `treasury`, `validator`), the network's USDC
the Broker held before and after (`held_before_micro_usdc`, `held_after_micro_usdc`), and each `step`
(`seed`, `poke`, `buy`) with its `chain_round`, its block's `time`, its `refused` code and arguments or
null, and for a buy that took effect `bought`, the `Bought` event's `usdc_in_micro_usdc`,
`lpt_out_wei`, `burned_wei`, `max_in_micro_usdc` and `twap_x112`; and `outcome`: its `code`, the round
it was found at (null for `RECONCILED`) and what it found.

| Outcome | When |
|---|---|
| `RECONCILED` | None of the four below |
| `SETTLED_OVER_BOOKED` | At a round's end, an app's settled to date on a node exceeds its booked to date |
| `BOOKED_UNSETTLED` | When the drain ends, an app has booked more on a node than was settled |
| `CALCULATOR_DIFFERS` | A round line's `kept`, `eligible_wei` or `capped_wei` is not the calculator's for its fees and stake; live, a node's node amounts in `FeeSettled` over the run are not the sum of its `kept`; a claim minted other than its earning round's `eligible_wei` (every score is 10^6), or a node's `minted_wei` is not what its claims of the round minted; or the explorer's fees, stake, eligible reward, fee share, stake share or capped amount for that chain round is not the record's; or `run.json`'s buyback split is not the deployment's, or a buy's purchase or refusal, or the network's USDC held after it, is not the calculator's buyback case for every ticket the record settled and the chain's steps at their rounds and times, or what was held before less what the buys spent is not what was held after |
| `INCOMPLETE` | The run stopped early, the explorer's index did not reach the chain's last block, the explorer does not show a node, app or delegator by its name, the file has `[buyback]` and no buy ran, `run.json`'s pool is not the file's, or its buyback steps are not a seed, a poke and a buy that was bought or refused, a claim names a chain round the record has no line for, or the record does not hold together: a claim succeeded outside its earning round's claim window (the earning round plus the reward delay in force, to 21 rounds after, R-12), or a value the file's `[deployment]` changes is missing from `run.json`'s `changed_parameters` or `stand_ins`. The reader refuses such a record too |

**The report.** A run leaves `report.html` in its folder (`../report.py`
says what it shows); it adds no field to the record. A delegator's
**yield** is its LPT reward over
the run divided by its average bonded stake, sampled at the start of each
of the file's rounds the record holds, the drain left out: a return in
simulated LPT over the run, not a yearly rate. Its
LPT reward is its parts of the rounds its nodes claimed in the run,
withdrawn or not, from the calculator's ledger replaying the record's
acts on stake (starting bonds the round before the file's first, each
act in the chain round of its file round). Its bonded stake in a round is
its starting bond with the bonds, rebonds and unbonds before that round; a
transfer moves it and it stays bonded.
