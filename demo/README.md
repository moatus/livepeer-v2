# The demos

Each demo runs the real programs on a fresh local chain, with keys it makes
itself, and checks what it reads from the chain against the calculator.
`./dev demo` runs the rewards demo; `./dev demo <name>` runs another:
`payments`, `full`, `buyback`, `light`, `container`, `upgrade`, `fee-shares` or `buyback-split`.

## What a run needs

It needs `git`, Python 3.10 or later, [Foundry](https://getfoundry.sh)
(`forge`, `anvil`, `cast`), Go 1.27 or later and Docker, whose daemon your
user can reach. Go fetches the exact toolchain the node names if yours is
older. `./dev doctor` checks all but Docker. The first run also
needs the internet: it fetches the node's pinned commit from GitHub and
builds it, its Go modules, the tiny model (about 145 MB, checked against its
sha256) and the model server's image (pinned by digest). These are kept in
`.cache/demo/`, so later runs start at once. A run takes about three minutes.

It uses fourteen local ports from 27700 (`LP2_DEMO_PORT_BASE=28000 ./dev demo`
moves them), below the ports Linux gives outgoing connections (from 32768),
so none of them can be taken by one. It stops everything it started when
it ends, including on Ctrl-C. Two runs at once need separate checkouts as well as separate ports,
since each run starts by clearing `.cache/demo/run/`. It never touches a
public chain: everything runs on a local chain with throwaway keys made by
the run.

## One reward cycle with scripted validators

`./dev demo` runs one full reward cycle, the one the shared example
`ledger-cycle` describes, on a fresh local chain with four nodes running
the real node. Holders bond test LPT to the nodes, the nodes are paid in
mock USDC for real jobs, and scripted validators (`programs/validators`,
run from `demo/validators.script`) opt in, take the three seats and vote on
the nodes. Each node then claims its round's LPT reward at the median of
the votes, split between its payout address and its holders, and the
validators are paid for the rounds they sat. Along the way it shows the
refusals: a claim too early or by someone else, a second claim or
withdrawal, a vote by a validator not seated. It stops the keeper while a
round ends: anyone may start the next round, and the restarted keeper
mints what was missed, in full.

Every balance, stake, mint and refusal read from the chain is printed
beside the calculator's figure for the same steps and checked against
`ledger-cycle`'s worked figures. The run is then written as three files of
cases (`ledger-case.json`, `validators-case.json` and
`validator-pay-cases.json`), and `./calculator/check` runs on each. The
node, the keeper, `lp2-fund`, `lp2-stake` and the scripted validators send
every transaction; the demo itself only registers nodes, gives out test
LPT and mines empty blocks where it would otherwise wait for the chain.
Last, the treasury, which each round paid its treasury amount, sends half
of what it holds to another address in a transfer its own key signs, and
the balances before and after are printed.

What it does not show: a validator's score is the script's choice, not a
judgment of work, and the set changes only when someone calls Scores (here
an opt-in), not whenever stake moves.

## A network that keeps running

`demo/network start` starts a local Livepeer network and leaves it running,
with paid jobs arriving on their own, so that it can be watched and used
rather than checked. It runs on one machine, or on two:

```
demo/network start
demo/network start --remote HOST --remote-dir DIR     the hub there, the edge here
demo/network status
demo/network call frame --clip sunrise --at-ms 3000   one paid job now, and its record
demo/network call classification "Rain is expected tonight."
demo/network call hello "Maya"
demo/network reconnect                                the edge again, after its machine rebooted
demo/network explorer                                 build and restart the explorer
demo/network stop
```

It needs more than the demos above, and `./dev doctor` does not check it:

| Where | Needs |
|---|---|
| Both | Linux with systemd user services, `git`, `curl`, and Python 3.12 or later as `python3`. The pinned Foundry and Go are installed when missing (`tools/setup`) |
| Hub | Docker, [uv](https://docs.astral.sh/uv/) (on the path or in `~/.local/bin`), and Python's `venv` and `pip` (`python3-venv` on Debian and Ubuntu). The other Python packages are installed at their pins on the first start |
| Edge | `ffmpeg` with libx264, `ffprobe`, and `numpy` for the `python3` that runs `demo/network` (`python3-numpy` on Debian and Ubuntu); `ssh` with `--remote` |

On one machine it needs all of them. The first start also needs the internet,
for the pinned sources, packages and images, and a language model of about
490 MB.

What runs:

| Where | What |
|---|---|
| Hub | Anvil with the full system's contracts (`deployments/full-local.json`), the keeper, the on-chain directory, the explorer, two apps that pay, and two nodes: Studio, a 0.5B language model on CPU, and Beacon, the hello-world app of the Livepeer runner examples |
| Edge | Harbor, a node serving the media worker (`media_runner.py`) |

Each node is the unmodified node's orchestrator with its own throwaway key.
It registers, bonds test LPT to itself, publishes its address on the
Registry, redeems its own tickets, and claims its LPT rewards. The
Subtitles app sends its jobs through the unmodified inference gateway, and the Clips
app sends its own through Builder Core. Each has its own payer and the
unmodified node's signer, and finds the nodes through the directory.

Beacon's runner is the upstream example, unchanged and at a pinned commit,
started by the simulator's launcher (`simulator/hello.py`). It registers with
its node by heartbeat through the gateway SDK, with a secret made for that
start, and a paid `POST /hello` with a name is answered `Hello, <name>!`.
When the node restarts, the running runner's next heartbeats register it
again. When the runner itself exits it is started again, and registers anew.

Two pages open on the machine where `start` was run:

| Page | What it is for |
|---|---|
| `http://127.0.0.1:28716/` | Send one job: a line to classify, a frame or the details of a sample clip, or a greeting for a name. The form goes through the same apps and the same budget as every other call, and then opens the job's record |
| `http://127.0.0.1:18787/` | The explorer, which only reads. Its Activity page shows each job beside its settlement |

The apps send a call every 15 seconds (`--every`) and at most 2,000 in all
(`--calls`), and the payers are funded for that many and no more. Calls in
`activity.jsonl` paid by any other payer do not count against that budget.
Every start
is fresh: a new chain, new keys and empty records. A node takes part as soon
as the directory lists it, and `start` says the network is up once the apps
have found a node for every kind of job. `GET /status` on the sending page's
port lists those kinds as `offered`. A program that exits is started again, except
the chain, whose state ends with it.

With `--remote`, HOST needs a checkout of the same commit at DIR, and SSH
access without a prompt. One SSH connection carries everything between the
machines, loopback to loopback; nothing listens on any other address. Each
part is a systemd user service, so it keeps running after the shell closes;
on a machine where nobody stays logged in, `loginctl enable-linger` must be
on.

Nothing starts at boot. When the edge's machine has rebooted and the hub has
kept running, run `demo/network reconnect` on the edge's machine. It takes
the host from the last `start --remote`, reads the hub over SSH, and starts
the edge's service only when the hub runs the same chain and lists the same
Harbor address as the state saved here. It then waits until all four kinds
of job are offered. It never starts, stops or clears the hub or the
explorer. An edge that is healthy is left as it is, and so is one whose
service is running but not all answering yet: `reconnect` waits for it.
With no saved state, no answer from the hub or a different chain, it says so
and changes nothing. A hub that has itself stopped cannot be
reconnected to, since its chain ended with it: that takes a new `start`.
The edge it starts is held to that chain and that Harbor each time it runs:
if either has changed, it stops and leaves the saved keys as they were.

The hub keeps its state in `.cache/network/hub/`: `activity.jsonl`, a JSON
line for each finished call, failed ones too; `labels.json`, the accounts'
names; `explorer.json`, the explorer's arguments; and `logs/`. The edge's is
`.cache/network/edge/`. A record's `ticket` is the hash of the ticket the
payer signed for that call, read by `lp2-receipt` on its way from the
signer. It says what was paid with, not that it settled: the node redeems it
about a minute later, and the Broker's `FeeSettled` event for that hash is
the settlement. The explorer, on `http://127.0.0.1:18787/`, matches the two.
A ticket goes with its request, so a job whose runner then fails is recorded
as failed and still settles.

A record also says where its job came from. `source` is `form` (the page),
`script` (the apps' own pace) or `api` (`demo/network call`, or any other
`POST /call`). `via` is `Inference Gateway` or `Builder Core`. `worker`, on a
call that succeeded, is the model's ID, `FFmpeg`, `FFprobe` or `hello-world`. These
are the app's own report, like the rest of the record, and settle nothing.

Prices are 0.02, 0.005 and 0.05 mock USDC a job, and rounds are 50
one-second blocks. Claims open seven rounds after a round, about six minutes in. The
buyback waits for an hour of the pool's average price, so its first buy is
about an hour in. No validators are seated, so nobody scores the work.

### Check the request page and media worker

From the repository root, these checks start local HTTP services. The
request page uses a stand-in for the paid node. The media test renders
clips and needs `ffmpeg` and `ffprobe`. Both use dependencies beyond the
standard fast checks. With `uv` installed, run them separately.

```sh
uv run --no-project --with aiohttp==3.14.5 python3 -B demo/test_request_ui.py
uv run --no-project --with numpy python3 -B demo/test_media_runner.py
```

### On a deployment that is already served

`demo/network attach` runs the same nodes, apps and pages on the contracts a
local `demo/public-run full` handed over, while `demo/public-run serve` runs
on them ([PUBLIC.md](PUBLIC.md)). It deploys nothing and starts no keeper or
faucet of its own. It is for one machine and a local Anvil only, and runs in
the foreground:

```
demo/network attach --deployment DIR --rpc-url http://127.0.0.1:PORT
```

DIR is the `LP2_STATE_DIR` of `full` and `serve`, and the URL is their chain's.
From DIR it reads `deployment.json`, `manifest.json` and `labels.json`, and no
key. It refuses, before it changes anything, a URL that is not loopback, a
deployment on a public chain, a chain that is not an Anvil holding that
deployment, and a port in use. It needs what the table above lists for both
the hub and the edge, except systemd.

When it says `up`, send jobs from the page at `http://127.0.0.1:29716/`; each
opens its record in the explorer at `http://127.0.0.1:29720/`. The apps send
nothing on their own: `--every 15` makes them send a call every 15 seconds.
Either way it pays for at most 20 calls in all, or `--calls N`.

- **Money.** It makes new keys, with gas set by Anvil. Each node bonds the
  faucet's grant (Beacon 800 of it). Each app mints its own mock USDC, deposits
  what the calls can cost, and sets 1 USDC aside for each node it pays.
- **Names.** It adds its three nodes, and its two apps marked simulated, to
  DIR's `labels.json`, and changes no name already there. Both explorers read
  that file, so `serve`'s shows them too, with no restart.
- **Ports.** It uses 29701 to 29720, beside the ordinary network's.
  `LP2_NETWORK_PORT_BASE` moves them. With that set to 29700, `demo/network
  call` sends a job here too. `start`, `status` and `stop` never act on it.
- **Stopping.** Ctrl-C stops what it started and takes its nodes off the
  Registry's list; the chain and `serve` keep running. First wait until the
  explorer shows each payment settled: a ticket waits 40 blocks, and only its
  own node redeems it. `serve` may be stopped and started while it runs. It
  ends by itself about a minute after the chain does. `kill -9` leaves its
  programs running, and the next attach then refuses their ports.
- **Every start is fresh.** Its state, `.cache/network/attached-29700/`, is
  cleared, and the nodes and apps get new keys. Those of an earlier run stay on
  the chain and in `labels.json`, under the same names.

## Paid jobs with no stake

`./dev demo payments` runs paid jobs against the payments rulebook. What it
does, in this order, printing each step:

1. Starts a fresh local chain, deploys the payments contracts, and starts the
   tiny model, the node's orchestrator for a node N, and a signer for each
   of two payers, P and P2.
2. **Refusal 1.** N is not registered, so the orchestrator will not issue a
   payment challenge (HTTP 502). N registers, for free and with no stake,
   and the same request gets a challenge (HTTP 402).
3. P puts 10 USDC of mock USDC in its deposit and sets 0.02 USDC aside for
   N (its earmark). The orchestrator checks each ticket alone against the
   deposit and the earmark, not everything it already holds unredeemed, so
   N may hold more in tickets than the earmark guarantees.
4. **Six real jobs**, each paid with one ticket of 10,001 micro-USDC, which
   the node redeems itself. Every balance read from the chain is printed
   beside the calculator's figure for the same steps, and then checked
   against the worked figures: P's deposit 9,939,994, the earmark
   20,000, N's wallet 30,000, the network share 30,006, N's fees 60,006.
   The USDC the Broker actually holds is checked too: it must equal the
   deposits, earmarks and network share, and all mock USDC in existence
   must equal what the demo minted for the payers.
5. **Refusal 3.** Ticket 1's redemption is sent again: the Broker refuses
   it with `TICKET_USED`.
6. **Refusal 2.** P2 sets nothing aside for N: its signer will not sign,
   and when it signs while an earmark is there and P2 then asks for the
   earmark back, the orchestrator itself refuses the payment.
7. **999 junk registrations**, then a job that moves the same amounts.
8. **The keeper stopped for five round lengths** (250 blocks): a job is
   still paid, in the same round, and the restarted keeper starts one
   round, skipping none.
9. **A release requested right after a job.** P asks for its whole deposit
   and earmark back while N holds the job's ticket. N is shown 0 at once,
   the ticket is still paid in full, and three rounds later P receives the
   rest.
10. Writes the whole run as a `ledger` case, built from what the demo sent
    and what the chain's views show, and runs `./calculator/check` on it.

The demo mines empty blocks where it would otherwise wait for the chain,
for example the 40 blocks before the node redeems a ticket.

## Buyback, authority changes and settlement recovery

`./dev demo full` starts a fresh local chain and runs paid jobs through
the node. It shows an announced parameter change taking effect seven
rounds later, a withdrawn change leaving the old value in force, and a
new operator key claiming while the old key is refused. It restarts the
node during settlement and checks that each payment is collected once.
The keeper buys and burns test LPT. The demo checks the figures against
the calculator. It also runs `lp2-explorer` for the node and checks the
explorer's figures against the chain, and those of a claimed round against
the calculator.

## The buyback

`./dev demo buyback` runs the buyback's walk on a fresh local chain,
with no node or model. It deploys the rewards demo's contracts, then the test
pool, Parameters, which names the Buyback as the one executor that may
draw the network share, and the Buyback. It sends 7 test LPT to the Buyback beforehand. Each of the walk's
22 steps (paid jobs, the pool's seeding, trades, pokes and buys) is a
transaction at the walk's own time, and each line is checked against
the shared examples: every buy's USDC in, LPT bought and burned, average price and
bound, and every refusal by its code and arguments, step 20's `SLIPPAGE`
included, printed as expected. It then checks that supply fell by exactly
the LPT the Bought events burned, that the 7 LPT sent beforehand is still
there, writes the run as a `buyback` case into a copy of the shared
examples and runs `./calculator/check` on it. It runs `lp2-keeper
--once --parameters-address` twice: after round 9's buy it logs
`ALREADY_BOUGHT` as expected and sends nothing; in round 10 its call would
succeed, so it buys. Last, it moves the buyback without redeploying: with
`lp2-keeper` left running, the governance stand-in announces a second
Buyback as the executor and a second test pool as the pool. In the round
before the change counts, the second Buyback's buy is refused at the
Broker and the first one's succeeds. From the round it counts, the
running keeper pokes and buys at the second Buyback, whose buy has the
walk's first buy's figures, and the first Buyback's buy is refused at the
Broker with nothing moved. Its stand-ins are named in
`deployments/full-local.json`.

## The standing services: a node joins and is paid

`./dev demo light` runs, on a fresh local chain with the rewards demo's contracts
and no model or Docker, the services that keep a testnet's traffic going.
Each node runs the unmodified node's orchestrator in front of
`lp2-responder`, a light responder that answers each paid request with a
small JSON echo. `lp2-sender` holds the payer's key, beside the payer's
signer on loopback, and answers joins. A registered node joins by posting
to the sender's `/join`:

```json
{"node": "0x…", "url": "https://…", "issuedAt": 1795000000, "signature": "0x…"}
```

`signature` is the node key's EIP-191 personal signature (`cast wallet
sign`) over the bytes
`lp2-join:v1:<chainId>:<registry>:<node>:<url>:<issuedAt>`, with the
Registry's and the node's addresses in lowercase 0x hex and `issuedAt` in
Unix seconds. The answer is 200 when the node is listed or its URL
updated, and otherwise a refusal with one stable code. The checks a join
must pass, in order, each refusal's code and status, and how the sender
pays are in the header of
[`programs/cmd/lp2-sender/main.go`](programs/cmd/lp2-sender/main.go). A
node operator needs an orchestrator reachable at a public URL, its runner,
and test ETH for gas: one registration, then one redemption for each paid
request, about one a round, since every ticket wins.

The demo sends each join that should be refused and checks its code. It
then shows nodes N and M paid once a round with nobody acting, a node whose
runner never answers given up at the 10 s bound while they are still paid,
and a sender restarted within a round paying nobody twice, and it reads
each node's tickets and payouts from the chain. A run takes about three
and a half minutes, and uses 14 local ports, from 27700 to 24 above it.

Beside the sender runs `lp2-faucet`, which holds a faucet account's key and
gives each node the Registry shows registered one grant of test LPT (1,000
unless set), once, so that a node has LPT to bond before it starts. It
answers nothing: an operator sees the grant in its node's own balance of
test LPT. Before it broadcasts a grant it writes the signed transaction to
a journal, so a crash at any moment never grants a node twice and never
loses a grant; the header of
[`programs/cmd/lp2-faucet/main.go`](programs/cmd/lp2-faucet/main.go) says
how, the log lines it writes, and how to run it. The demo kills it three
times with a grant in flight, and the token's Transfer logs then show every
registered node granted exactly once.

## The operator container: a node from one command

[`programs/container/`](programs/container/README.md) builds one image
that runs a node on the testnet: the unmodified node's orchestrator,
`lp2-responder`, `lp2-stake`, `lp2-explorer` and an entrypoint over them.
Started with one command, it makes a node key and an operator key, prints
both addresses to be funded with test ETH, and from then on needs nobody:
it registers the node, waits for the faucet's grant, makes the operator
key the node's operator, bonds the grant to the node, starts the node once
the bond counts, joins the sender, and each round claims and withdraws the
LPT reward that is due. Each step asks the chain first and does only what
is not done, so a restart at any moment repeats nothing. Its
[README](programs/container/README.md) is the operator's instructions:
how to run it, what to fund, which port must be reachable, how long each
step takes and how to read its explorer.

`./dev demo container` builds the image and runs it on the full system's
contracts on a local chain mining a block a second, with the services
running as `./dev demo light` runs them. After it funds the two keys, the
demo only kills and restarts the container, at the moments a restart must
survive, and starts others beside it: a second on the same data folder,
which refuses to start, and three whose RPC provider fails. It then reads
from the chain that nothing was done twice, writes the run as a ledger case
that `./calculator/check` reproduces, and checks the container's explorer
against it. The pool is not seeded, so no buy
draws the network share or burns LPT and the case holds every LPT and USDC
movement. A run takes about 12 minutes once the image is built. It uses
seven local ports, from `LP2_DEMO_PORT_BASE` (27700 unless set) to 30 above
it; the chain and the sender also listen on Docker's bridge address, where
the container reaches them.

## Replacing a contract's code in place

`./dev demo upgrade` replaces the Broker's code on a running full system,
on a local chain, with `BrokerWithTicketCount` (the Broker with a ticket
counter), by the same command a team runs on the public testnet,
`demo/public-run upgrade`. It shows the command's gates refusing before
anything is sent, the command killed and run again at each step with one
announcement and one apply in all, every view reading the same across the
apply, and a stop drill, with every figure reconciled against the
calculator; `demo/upgrade.py` describes each step. A run takes about four
minutes; it uses the rewards demo's ports and Docker.

`./dev demo fee-shares` deploys the full system from the contracts of the
last commit before the holders' fee share (R-24), as git holds that commit,
and gives it the fee share by `demo/public-run upgrade`, with every view of
the old code reading the same across the apply. It runs no node: it signs
and redeems tickets itself and starts each round. Then a node sets its
share, a ticket is split as the shared examples split it, its holders
withdraw their parts, a node with no stake has its pot released to its
payout, and each refusal on the way is seen; the run is written as a
ledger case that `./calculator/check` reproduces, and the explorer's fee
figures are checked against it. `demo/feeshares.py` describes each step. A
run takes about two minutes, with no Docker; it uses two local ports, the
chain's and the explorer's.

`./dev demo buyback-split` deploys the full system from the contracts of
the last commit before a buy's unburned LPT was paid out (R-28), as git
holds that commit, and replaces Claims, the Buyback and Parameters by
`demo/public-run upgrade`, in that order, with every view of the old code
reading the same across each apply. It runs no node: it signs and redeems
tickets itself, starts each round and moves the chain's time. Then G
lowers the burn share; each buy burns its share, pays the treasury its cut
and hands Claims the rest, the share mints and the node's claims pay it
out, and `lp2-keeper` burns what the claims did not pay once each window
has closed. The run is written as a ledger case, and its buys that burned
all they got as a buyback case, which `./calculator/check` reproduces; it
ends with each round's node slice, what was paid and what was burned.
`demo/buybacksplit.py` describes each step. A run takes about four
minutes, with no Docker; it uses one local port, the chain's.

## Run results

Each ends with `DEMO PASSED` and exit 0 when every figure is equal and every
behaviour was seen, `DEMO FAILED` and exit 1 naming each figure or
behaviour that was not, or `DEMO NOT RUN` and exit 2 when a tool, a
download or a port was missing. If a node's orchestrator or signer exits
or does not answer as it starts, the run stops there, naming it, the last
line it wrote and its log. The run's log (`demo.log`), the contract
addresses, the cases and, in `logs/`, one file of output for each process it
started (`orchestrator-N.log`, `keeper.log`, `validators.log`, ...) are in
`.cache/demo/run/`; check a case file again with, for example,
`./calculator/check .cache/demo/run/validators-case.json`.

Every stand-in the payments and rewards demos use (the local chain, mock USDC, the fixed price,
every ticket winning, 50-block rounds, the tiny model, Parameters with no
key (so every value is the deployment's) and no buyback, and in the rewards demo
test LPT and its genesis supply, the treasury address, the scripted
validators, three validator seats for the paper's 33 and the keeper) is
named in its manifest,
`deployments/rewards-local.json` or `deployments/payments-local.json`, which
it reads its settings from.
