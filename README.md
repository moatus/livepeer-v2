# livepeer-v2

A working testnet of the October 2026 Livepeer 2.0 litepaper: its rules
written out to the exact number, an independent calculator that computes
them, the contracts, and the programs that run a real node against them.

This is an independent build for learning what the paper's rules do when
they run. It is not an official Livepeer release, and nothing here approves
a rule, a parameter or a mechanism for the Livepeer protocol. Every token
is a test token.

## Try the Arbitrum Sepolia testnet

[Send a request](https://v2.dopenodes.com/testnet), [see what nodes offer](https://v2.dopenodes.com/discovery)
or [follow a job to its ticket settlement](https://v2-explorer.dopenodes.com/activity).
The gateway is a separate service. This repository contains the node kit,
the contracts and the explorer.

**Running an orchestrator?** [Get the operator kit](https://v2-join.dopenodes.com/)
and follow [the setup guide](programs/container/kit/README.md). The kit
uses Docker Compose. You can run a small CPU relay, connect existing
Livepeer runners, or do both. [Check the source of a download](#run-a-node).

## What it does

- **Payments.** A registered node, with no stake, is paid in mock USDC for
  each job it serves, through the node's own ticket payments.
- **Rewards.** Holders bond test LPT to nodes, validators score the nodes,
  and each round's LPT reward is claimed seven rounds later and split
  between a node and its holders.
- **Buyback.** The network's share of fees buys test LPT from a pool at a
  time-weighted price and burns it.
- **Parameters and keys.** One authority changes a value with seven rounds'
  notice. A node hands the key that acts for it to another key.
- **Upgrades.** Every contract but the tokens, the test pool and the
  Controller sits behind a proxy. Its code is replaced at the same address,
  with its stored state kept, seven rounds after an upgrade key announces
  it, or at once while a pause key has stopped that side.
- **An explorer** of a deployment, read from the chain alone, for the whole
  network or for one node's operator.

We pin [livepeer/node](https://github.com/livepeer/node). The operator
image carries [one change for fixed prices](nodefork/README.md) so each
app can charge its own price on the same node.

## Quick start

```sh
./dev doctor    # what this machine has and lacks
./dev verify    # the fast checks: builds, unit tests, every worked case
./dev demo      # one reward cycle on a local chain, with real nodes
```

You need `git`, Python 3.10 or later, [Foundry](https://getfoundry.sh) and
Go, at the versions `tools/versions` pins, and Docker for the demos that
run the node. `tools/setup foundry go` installs the pinned Foundry and Go
under `.cache/tools` (Linux on amd64) and prints the folders to put on
`PATH`:

```sh
export PATH="$(tools/setup foundry go | paste -sd:):$PATH"
```

The first `./dev demo` fetches and builds the node and a small model, so it
needs the internet. Later runs take about three minutes. A demo runs on a
local chain with keys it makes itself and never touches a public chain.

## Layout

| Path | Holds |
|---|---|
| `rulebook/` | The rules, each citing the litepaper's page. `october-main-text-v9.md` is current |
| `vectors/` | The worked cases: 121 of them, with the exact numbers the rules must produce |
| `calculator/` | An independent calculator in plain Python. It computes every worked case from the rulebook alone |
| `contracts/` | The contracts and their tests (Solidity 0.8.30, Foundry). `interfaces/` is each contract's public shape |
| `programs/` | What runs beside the node, in Go (table below) |
| `demo/` | The end-to-end demos, and `public-run` for a chain you do not control |
| `simulator/` | The simulator: a scenario file of named apps, nodes and delegators, run on a local testnet or with no chain, and the record and report it leaves |
| `studies/` | The study command: a question, a grid of simulations run with no chain, and the scorecard that compares them; the studies that ship |
| `candidates/` | Rules proposed and not adopted, one folder each: a page written as a rule and its cases worked by hand. Only the calculator computes one; no contract implements it |
| `deployments/` | One manifest for each testnet version: what it contains and every stand-in it uses |
| `tools/`, `dev` | The checks behind `./dev` |

A rule is right when the calculator and the contracts, built apart, give the
same numbers for every worked case. `./dev verify` checks that on every
change, and each demo checks what it reads from the chain against the
calculator.

### Programs

| Program | Does |
|---|---|
| `lp2-keeper` | Starts each round, and buys and burns when a buy would succeed |
| `lp2-fund` | Puts a payer's mock USDC into its deposit and earmarks |
| `lp2-stake` | A holder's or a node's staking and reward actions: bond, claim, withdraw, rotate the operator key, set the fee share and withdraw a holder's share of the fees |
| `lp2-params` | Announces, withdraws and shows a parameter change, as the authority |
| `lp2-sender` | Sends a paid request each round to every node that joins |
| `lp2-faucet` | Grants each registered node test LPT, once |
| `lp2-gas`, `lp2-activate` | Serve and request a one-time grant of test ETH for the node and operator keys |
| `lp2-observe` | Forward public requests to the node and record paid jobs for the local explorer |
| `lp2-catchup` | Redeem eligible tickets queued behind a ticket waiting for finality |
| `lp2-receipt` | Read the ticket in a signer's payment response |
| `media-gate/` | Check the gateway's authorization before passing a media job to a worker |
| `lp2-responder` | A light job a node can serve in place of a model |
| `lp2-explorer` | The explorer. It holds no key and sends nothing |
| `validators` | Scripted validators: stand-ins that vote what a script says |
| `container/` | The operator image, Compose kit and release command |

Each program's header comment says how to run it.

## Demos

| Command | Shows |
|---|---|
| `./dev demo` | One reward cycle: four nodes paid for real jobs, bonds, validator votes, claims, and the refusals along the way |
| `./dev demo payments` | Paid jobs with no stake, and what the Broker refuses |
| `./dev demo full` | The full system: a parameter change, an operator key rotation, a node restarted during settlement, a buy and burn |
| `./dev demo buyback` | The buyback step by step against the worked cases, with no node |
| `./dev demo light` | The standing services: a node joins and is paid each round with nobody acting |
| `./dev demo container` | The operator container, killed and restarted where a restart must be safe |
| `./dev demo upgrade` | A contract's code replaced on a running system |
| `./dev demo fee-shares` | The holders' share of a node's fees arriving as an upgrade of a system deployed from the code before it, with no node |
| `./dev demo buyback-split` | What a buy does not burn paid out to the treasury, the validators and the nodes, arriving as three upgrades of a system deployed from the code before it, with no node |

Each ends with `DEMO PASSED`, `DEMO FAILED` naming what differed, or
`DEMO NOT RUN` naming what was missing. [`demo/README.md`](demo/README.md)
says what each one does, what it needs and where its logs are.

## Simulate

Run these from the root of this checkout.

```sh
simulator/run simulator/stake-follows-fees.toml --fast   # no chain: a loop over the calculator, in seconds
simulator/run simulator/stake-follows-fees.toml          # a fresh local testnet, in minutes
```

`simulator/whole-cast.toml` is the whole cast in one file: apps on every
route, operators that act, holders of each strategy, validators, an actor
paying itself fees, a trader and the buyback, a parameter change and a node
down and back; its header says what it shows.

`--fast` needs only Python. Of the acts on stake it takes transfers,
claims and withdrawals of parts, and stops the run at any other. A live
run needs Docker only for a scenario with a gateway app. For the command
above, the first run without it downloads
about 30 pinned Python packages from the Python package index (or the
index or cache pip is set to use) into a virtual environment, fetches
Builder Core, the gateway SDK, the runner examples and the node from
GitHub at their pinned commits, and builds the node and its discovery
service with Go. A scenario with a gateway app also fetches the inference
gateway and makes its own environment with `uv`. Expect a few minutes for
that. The rounds come after it: `stake-follows-fees.toml`'s 18 rounds and a drain round,
at about 50 seconds each, take about 16 minutes. The environment, the fetched sources and the
built programs are kept under `.cache/` and reused while their pins are
unchanged; every run still starts a fresh local chain and its helper
programs, with keys the run makes, and never touches a public chain. Runs
one after another reuse the same ports; two live runs at the same time
each need their own checkout and ports, as in `LP2_DEMO_PORT_BASE=24000
simulator/run <file>` for the second.

Or open them in a browser:

```sh
simulator/explorer        # http://127.0.0.1:8080/; --listen 127.0.0.1:<port> for another
```

It builds `lp2-explorer` and starts it on the simulator's folder with no
chain: it lists the scenarios, Preview runs one `--fast` and shows its
report in the explorer's frame, and Runs lists every run kept, from there
or the command line; two of them ticked there are compared figure by
figure, as `simulator/compare` prints them. It needs Go besides what `--fast` needs, and serves
this machine only.

On a scenario's page, Copy makes it yours under a new name, in
`.cache/simulator/scenarios/`, and a form then changes its values, or its
whole text: `simulator/edit` writes only the values changed, and only when
the scenario reader reads the result. A file the reader refuses shows the
reader's code on the entry it names. The file stays yours to edit by hand;
the form reads it again at each load.

Deploy, beside Preview with how long `simulator/run --estimate` says a
live run takes, runs the scenario live on a local testnet that this same
explorer then reads: its Network, Rounds, Orchestrators and Apps pages
fill in round by round, each account named, and the run reads its
explorer figures from it. One live network at a time. Stop on the run's
page sends it one SIGTERM (it ends `INCOMPLETE` and closes its chain);
Ctrl-C at the explorer stops its runs the same way; a first live run
still fetching and building the upstream parts, before it has a page,
stops that step and leaves no run. When the run ends,
those pages keep its last read until the next Deploy. A deploy needs what
a live run needs.

Studies lists each study: those in `studies/`, yours in
`.cache/simulator/studies/`, and those of each folder given as
`simulator/explorer --studies <folder>`, a folder that holds study
folders, by question and by standing as `studies/study check` gives it. A study's
page shows that standing with its facts, then the comparison its
`page.html` holds, then its notes. Run again runs `studies/study run` on it
and then says whether every figure came out the same, what differed, or
why it was refused. One study runs at a time.

Each run leaves a folder under `.cache/simulator/runs/`, named for the
scenario's top-level `name` (not its file name) and the time, whose
`report.html` opens in any browser: the outcome, each node's stake share
against its fee share by round, the reward earned (eligible), minted by
claims and capped (never paid), fees, each app's jobs and payments,
operators' profit and delegators' yield. `simulator/report <run folder>`
makes it again from a kept folder. The console ends with the outcome:
`RECONCILED` when what each app booked on each node settled, but for any
tickets a fault lost, and the rule figures checked match the calculator's.

To add an app, copy a scenario, change its `name` so its runs are told
apart, and add an entry; its jobs are in the record's `acts.jsonl` under
`"who"` and on the page's Apps table:

```toml
[[apps]]
name = "my-app"
budget_micro_usdc = 100000000      # 100 test USDC
route = "lowest_price"             # which node each job goes to
demand = { caption = 1 }           # jobs a round, by capability
```

To run many fast runs and measure each, and to write a large cast from a
few numbers:

```sh
simulator/sweep <file>... --out <folder> --vary rounds 10 20 --seeds 3     # a table and a chart of each run's measures
simulator/cast-capital-used --capital-used 0.7 --nodes 12 --out <file>     # N nodes at a chosen starting share of capital used
simulator/cast-network <snapshot.json> --wallets 10 --out <file>           # one node per active pool of a network snapshot
```

Several files given to `simulator/sweep` are one axis of its table. Each
cast's header lists the arguments it takes and says how it lays out stake
and fees.

[`simulator/formats/`](simulator/formats/README.md) says everything a
scenario may say and what the record holds.

To ask a question of the simulator and compare the answers, write a study:
the question, a grid of settings and variants run the fast way, and a
scorecard of the same figures for each, with notes on what it found.

```sh
studies/study run <folder>     # every cell: scorecard.json and page.html
studies/study check <folder>   # its standing
```

[`studies/formats/`](studies/formats/README.md) says what a study holds,
starting with a quick start.

## Run a node

Use a separate testnet node and fresh test keys. The [operator kit](https://v2-join.dopenodes.com/)
needs Linux x86-64, Docker Compose v2 and a public hostname with HTTPS.
The kit includes the deployment file and pulls the image by digest.
No source checkout is needed.

1. Check the download, unpack it and follow the included
   [README](programs/container/kit/README.md#start). Set the hostname in
   `.env`. Choose sponsored test ETH if available or fund both addresses
   with Arbitrum Sepolia test ETH.
2. The default relay joins the test sender. To let other apps find the
   node, set `LP2_PUBLISH_SERVICE_URI=1`. The hostname stays in public
   chain history. A listing alone does not guarantee work.
3. To serve [native runners](programs/container/kit/README.md#native-runners),
   use their normal heartbeat or `[[Runners]]` configuration. Choose the
   test payers you accept. [Compare prices](https://v2.dopenodes.com/testnet?prices=1)
   for the same app on other nodes and set your own fixed price per call
   or session. Set `LP2_RELAY=0` to serve only your runners.
4. On the operator machine open <http://127.0.0.1:8080/> to check readiness,
   both balances, jobs and ticket payments.

### Match the download to its source

For per-app prices use the [current kit](https://v2-join.dopenodes.com/).
Check its archive against the SHA-256 shown there, then run
`sha256sum -c SHA256SUMS` inside the unpacked kit before editing it.
`kit.json` names the exact sources and image digest. `NOTICE` links to
the code.

The earlier [2026.12.19-3 archive](https://v2-join.dopenodes.com/lp2-node-kit-2026.12.19-3.tar.gz)
uses [core `5382c35`](https://github.com/moatus/livepeer-v2/tree/5382c35ee44998ffc70e08ad3842cadaa8050ec5/programs/container)
and [unmodified Livepeer node `4662540`](https://github.com/livepeer/node/tree/46625403286b54c032c49c27ef1cc31aaf100fba).
It predates per-app prices and the fixes to native payer checks, proxy routes
and ticket catch-up. With that earlier kit, leave the node's `Proxy` option off
and keep the IDs `light` and `media` reserved for the built-in apps, even
when you turn those apps off.

```sh
echo 'dc75b6658435f6824c5607a3a5e9648fcd16b2ea4595b8687eb244193b48adb0  lp2-node-kit-2026.12.19-3.tar.gz' | sha256sum -c -
```

The earlier image has digest
`sha256:0894c6f302010650ca9645dcfdd0ec9f728bfd8018f6874b1698899d97cf2110`.
See [how to build the image and kit](programs/container/README.md#the-compose-kit)
or [run a local network](demo/README.md#a-network-that-keeps-running).

## Explore a deployment

`lp2-explorer` serves a deployment's figures on `http://127.0.0.1:8080/`:
the network, every node, every payer and what each paid each node. Every
page has its JSON at the same path with `.json` added. It reads through
the RPC URL you give it and keeps a small index of the deployment's events
on disk, so a restart resumes where it stopped. The operator container
runs it for its own node. With `--activity FILE`, a log of the jobs an app
finished, it also has an Activity page: each job, and the settlement the
index holds for that job's ticket.

The Activity page lists 12 jobs and totals the latest 100. By default,
receipt links work for the newest 1,000 jobs. A public explorer can add
`--activity-history` alongside `--activity FILE` to retain links to another
20,000 jobs. These older receipts omit the request, response and image.
The explorer rebuilds the history from the same log on restart. Keep the
log intact. The flag does not change what the sender writes to disk.
Operator mode keeps its usual 1,000-job limit.

## Deploy to a public test chain

`demo/public-run` deploys to a chain it does not control, such as Arbitrum
Sepolia, from an RPC URL and keystores you give it, runs a node through
paid jobs and a reward cycle, and checks every figure against the
calculator. `demo/public-run upgrade`, `stop` and `lift` replace a
contract's code and stop or restart a side of a running deployment.
[`demo/PUBLIC.md`](demo/PUBLIC.md) says what to set, what it costs and how
long it takes.

## Status

The full testnet runs on Arbitrum Sepolia (chain ID `421614`). The
deployment in the operator kit starts at block `338823228` with Controller
`0x74671f36CA307674F7f02Da53a127Eb6408FfD62`. It has processed paid jobs,
claims and a buyback. The [November rewards deployment](deployments/public-arbitrum-sepolia-2026-11-21.json)
is an earlier test. For a new deployment, see [public-run](demo/PUBLIC.md).

This is a testnet. Validators are scripted, the pool and both tokens are
stand-ins, and one key holds each authority. Each manifest in
`deployments/` names every stand-in its version uses.

## Contributing

`./dev verify` must pass. [`AGENTS.md`](AGENTS.md) holds the rules for the
code and for commit messages, and [`SEAMS.md`](SEAMS.md) names the places
where money moves and authority is used, which get the closest review.

The main repository is hosted privately and this one receives its history
from there. A pull request opened here is brought over, reviewed and
landed there, and appears here with the next push. It is not merged with
GitHub's button.

## Licence

MIT, see [`LICENSE`](LICENSE). One file,
`contracts/src/money/TestPool.sol`, is a port of the Uniswap v2 pair and
is GPL-3.0-or-later, as Uniswap v2 is.
