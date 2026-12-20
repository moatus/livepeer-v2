# Run a node: the operator container

To join the running Arbitrum Sepolia testnet, [download the Compose kit](https://v2-join.dopenodes.com/).
It includes the deployment file. [Verify the download](../../README.md#match-the-download-to-its-source)
and follow [the kit guide](kit/README.md) for HTTPS, sponsored gas,
address publication and native runners.

The steps below run the image directly. The container makes two keys,
registers the node, bonds the faucet's grant of test LPT and claims rewards.
By default it also serves the light relay and joins the testnet's sender.
Its explorer shows the operator's progress and balances.

Everything here is a test network. The ETH is test ETH, the USDC is a mock
anyone can mint, and the LPT is test LPT with no value. Never send real
funds to the addresses the container prints.

## What you need

- A machine with Docker, where the container can run for days.
- A TCP port the internet can reach on that machine (8935 below). See
  "Ports" for what a home router or a mobile network does to that.
- A JSON-RPC URL for the testnet's chain (Arbitrum Sepolia for the public
  testnet), from any provider or your own node: see "Getting an RPC URL".
- Test ETH for that chain, from a public faucet, to fund two addresses.
- The testnet's deployment file: a URL (or a file) the testnet publishes.

## Getting an RPC URL

The container reads and writes the chain only through `LP2_RPC_URL`: the
node, the steps the container takes and the explorer all use it. For the
public testnet it is an HTTPS JSON-RPC endpoint of Arbitrum Sepolia.

- **Where to get one.** Arbitrum runs a public endpoint,
  `https://sepolia-rollup.arbitrum.io/rpc`, which needs no key and limits
  how fast it answers. Hosted RPC providers give a free plan with a key of
  your own, which they write into the URL they give you; Arbitrum's
  documentation lists them under "RPC endpoints and providers". Your own
  Arbitrum Sepolia node works too.
- **What it is asked.** Ordinary JSON-RPC over HTTP, several requests to a
  batch: reading views (`eth_call`) and blocks, sending the two keys'
  transactions, and reading the deployment's events (`eth_getLogs`). The
  explorer reads events in pages of 5,000 blocks, halves the page for the
  rest of its run whenever the provider answers that a range or a result
  is too large, and sends at most 5 requests a second. Free plans limit
  both the blocks one `eth_getLogs` may cover and the requests a second or
  a day, each provider differently.
- **Catching up.** The explorer reads the deployment's
  events once, from the deployment's first block, keeps them in
  `/data/index`, and from then on reads only new blocks, after a restart
  too. Every page shows how far it has read ("block X of Y") until it has
  caught up.
- **How to set it.** Give it as `-e LP2_RPC_URL=…` when you start the
  container. To change it, remove the container and start it again on the
  same data folder with the new URL; nothing else changes. The container
  stops if the URL is another chain than the deployment's.

When requests fail, every page of the explorer shows a banner from the
first failed request until the next one answered. It names the provider
and what went wrong, in fixed words; the container's log uses the same
words for the step that failed.

| The RPC provider ... | What it means | What to do |
|---|---|---|
| could not be reached | No connection: the host does not resolve, nothing listens at the port, or a firewall is in the way | Check the URL's host and port, and that the machine reaches the internet |
| did not answer in time | It took the connection but gave no answer in time (the explorer waits 30 seconds) | Wait for it, or use another provider |
| rate-limited the request (HTTP 429) | More requests than the plan allows, in a second or in a day | Nothing, if the banner comes and goes: the explorer waits (as long as the provider asks, or from 1 second doubling to 60) and asks again, and the container's steps try again every `LP2_POLL` seconds. If it stays, the plan's quota is spent: use another key or provider |
| refused the request (HTTP status) | An error status, most often 401 or 403: the key is wrong or no longer valid, or its plan does not include Arbitrum Sepolia | Check the key and its plan, and copy the URL again from the provider |
| redirected the request (HTTP status) | It answered with a redirect, which the container never follows | Give `LP2_RPC_URL` the URL it redirects to |
| answered with an error (code) | A JSON-RPC error, such as a method its plan does not offer | Use a plan or provider that offers `eth_getLogs` and batched requests |
| 's answer could not be read | Not a JSON-RPC answer, such as a web page: often a URL that is not the RPC endpoint itself | Check that the URL is the RPC endpoint the provider gives, path included |

While the banner shows, the figures on the page are those read last, at
the block the page names.

## Build the image

From a checkout of this repository:

```sh
docker build -t lp2-node -f programs/container/Dockerfile programs
```

The build fetches the node's source at the commit the deployment names,
builds its orchestrator and the helper programs, and takes a few minutes
the first time. The image runs as user 10001, never as root.

## Run it

```sh
docker volume create lp2-node
docker run -d --name lp2-node --restart unless-stopped \
  -v lp2-node:/data \
  -p 8935:8935 -p 127.0.0.1:8080:8080 \
  -e LP2_DEPLOYMENT=https://<the testnet's deployment file> \
  -e LP2_RPC_URL=https://<your Arbitrum Sepolia RPC URL> \
  -e LP2_PUBLIC_URL=http://<your public IP address or host name>:8935 \
  lp2-node
docker logs -f lp2-node
```

The data folder, `/data` in the container, holds the two keys, the node's
payment database and the logs. A named volume, as above, starts owned by
the container's user. To keep it in a folder of your own instead, make the
folder writable by user 10001 (`sudo chown 10001:10001 <folder>`), or run
the container as yourself by adding `--user "$(id -u):$(id -g)"`, and give
`-v <folder>:/data`. Without either, the container stops with
"/data is not a folder that user 10001 can write".

One container runs on one data folder: a second one started on the same
folder stops at once with "another container is running on /data;
refusing to start". A data folder belongs to one deployment; for a new
deployment, use a new folder.

## What to fund

On its first start the container makes two keys and prints both addresses:

```
node key N 0x…; operator key H 0x…
fund both keys with test ETH on chain 421614: N 0x… holds 0 wei, H 0x… holds 0 wei
```

The keystores and their password stay in `/data/keys` and are never
printed. Send test ETH to both addresses. N is the node: it registers,
names H as its operator key, moves the faucet's grant to H, and after that
is used by the node alone, for one redemption of each paid request (every
ticket wins, so about one a round, each 145,000 to 219,000 gas). H is the
operator key: it accepts that role, bonds the LPT to N, and makes every
claim and withdrawal, about one of each a round. N spends the most: at a
gas price of 0.1 gwei a redemption costs about 0.00002 ETH, and there are
about 144 rounds a day. The explorer warns when N's ETH falls below 0.001.
When a key runs out, the step waits or fails and is tried again; fund it
and the container carries on.

## What happens, and how long it takes

| Step | When |
|---|---|
| N registers | as soon as both keys hold ETH |
| The faucet grants N 1,000 test LPT | within seconds of the registration |
| N names H its operator key, moves the grant to H, H bonds it to N | about a minute |
| The bond counts | from the next round: up to one round (about 10 minutes on the public testnet) |
| The node starts and joins the sender | at once; the sender sends the first paid request within seconds |
| Paid requests | one a round from then on |
| Fees count | in the round the node redeems the ticket, about 40 blocks after it |
| The first claim | 7 rounds after the first round with fees, about 70 to 90 minutes |
| Each withdrawal of H's part | within `LP2_POLL` seconds of the claim |
| With `LP2_FEE_SHARE`, the share | sent at the first check after the node starts; it counts from the next round |
| H's share of N's fees | withdrawn within `LP2_POLL` seconds of the round's end, and a pot of a round with no stake released to the payout address |

So the first claim comes about one and a half to two hours after the keys
are funded. Every step asks the chain first and does only what is not
done, so a restart at any moment (`docker restart lp2-node`, a reboot, a
crash) finishes the work without repeating a registration, a bond or a
claim. A program that exits stops the container, and `--restart
unless-stopped` starts it again.

The grant is a finite testnet subsidy: one grant to each registered node,
while the faucet holds test LPT and until it has granted the most nodes it
allows. A node registered after that waits for its grant; the container
says so in its log, and nothing else happens until the grant arrives.

## Ports

The testnet's sender must open a connection to `LP2_PUBLIC_URL`: it checks
the node there when it joins, and sends each paid request there. Inside
the container the node listens on all interfaces at the port that URL
names (8935 above, or 80 and 443 for a URL with no port), so publish that
port (`-p 8935:8935`). Any port from 1 to 65535 works except the
explorer's (`LP2_EXPLORER_LISTEN`, 8080), however either is written
(`08080` is 8080): the responder and the node's metrics listen on loopback
inside the container and move off the port the URL names. The container's
log says at start which ports it chose.

The node answers plain HTTP. An `https://` URL needs something in front of
it, such as a reverse proxy or a tunnel, that holds the certificate, ends
TLS and forwards plain HTTP to the container's port.

- The URL must resolve to a public address: the sender refuses private,
  loopback and other reserved addresses.
- **A home router** sends nothing in by default. Forward the TCP port from
  the router to the machine (port forwarding), and use the router's public
  address in the URL. A firewall on the machine must also let it in.
- **Carrier-grade NAT** (many mobile and some home connections: the
  router's own internet address is in 100.64.0.0/10 or another private
  range) cannot be reached from outside at all, and forwarding does not
  help. Run the container on a machine with a public address, such as a
  rented server, or behind a tunnel that gives you a public URL and
  forwards it to the container's port.
- Until the node can be reached, the join is refused with `UNREACHABLE`
  and the container tries again every `LP2_POLL` seconds; the log shows the
  sender's answer.

The explorer is published on the host's loopback only (`-p
127.0.0.1:8080:8080`): it is for you, not the internet. On a remote
server, reach it through an SSH tunnel (`ssh -L 8080:127.0.0.1:8080
<server>`).

## Let apps find your node

Joining the sender gets your node paid by the sender. Apps find nodes
another way: an on-chain directory reads the address each node has
published on the Registry. The container publishes yours only if you ask:

```sh
  -e LP2_PUBLISH_SERVICE_URI=1 \
```

After the node has joined, the operator key H then sends one transaction,
`setServiceURI`, with `LP2_PUBLIC_URL`, and the log says `public address:
sent: …`. A restart finds the address there and sends nothing.

- **It is public, for good.** Anyone can read the address and which node it
  belongs to. A later change replaces it, but the old one stays in the
  chain's history. If your home address must stay private, do not set this.
- **What is accepted.** `http://` or `https://`, a public IP address or a
  full host name, and an optional port, such as
  `https://node.example:8935`. A user or password, a path (a final `/`
  too), a query, a fragment, a private or loopback address, or a bare name
  such as `localhost` stops the container at its start, before it makes a
  key.
- **Gas.** H pays for it: about 130,000 gas the first time.
- **Another address is never replaced unasked.** If the Registry already
  holds a different one, the log names it and nothing is sent. To move your
  node, start the container with the new `LP2_PUBLIC_URL` and
  `LP2_PUBLISH_SERVICE_URI=replace`, then go back to `1`.
- **Turning it off does not unpublish.** Without the setting the container
  sends nothing, and an address already published stays.
- **Older deployments** have a Registry that keeps no address. The log then
  says `not published`, nothing is sent, and the node runs and is paid by
  the sender as before.
- **Being found is not being paid.** Each app pays from its own payer, and
  that payer must first hold a deposit and an earmark for your node:
  whoever runs the app sends both with `lp2-fund --deposit … --earmark …
  --node <N>`. The sender does this for itself only, and nothing does it
  for an app. Until then an app's signer refuses the payment.

## Read the explorer

Open <http://127.0.0.1:8080/>; it reloads itself every 15 seconds, and
`/orchestrators/<N>.json`, N being the node's address, holds the same
figures. The sidebar leads to the whole testnet: `/network`,
`/orchestrators` (every node) and `/apps` (every payer). Every 15 seconds the explorer reads the chain, every figure at one
block, and the page shows what it read last; a figure that could not be
read says "unavailable". It keeps an index of the deployment's events in
`/data/index`, so after a restart it reads only the blocks since. An index
an earlier explorer wrote, which lacks events this one reads, is read
again once from the deployment's first block.

- **The node**: registered or not; its operator key, which is H once the
  rotation is done; its payout address, N itself; its stake this round,
  which is H's bond once it counts; the score a claim made now would read;
  its test USDC, the node's half of each paid request; and N's ETH.
- **Each recent round**: the fees counted for the node and its stake, and
  where the round's reward stands: waiting (not yet claimable), claimable
  from and until which round, claimed (with the score the claim applied,
  what it paid and the pot for the node's holders), or expired. "Own bond"
  and "own part" are N's own, and stay 0: the bond and the parts are H's.
  H's withdrawn parts arrive as test LPT in H's own balance.
- **Holders**: every account the stake ledger's events pair with N, H
  among them, with its bond with N this round, the stake it counts for N
  from the round's start. A holder whose bond falls to zero stays listed.
- **The testnet**: the round, when it started, the fees this round, the
  validator set, and the buyback's latest buys and burns.

The container's own log (`docker logs lp2-node`) says each step it takes,
and each claim and withdrawal it sends. The node's, the responder's and
the explorer's logs are in `/data/logs`. When a request to the RPC
provider fails, the container's log and the explorer's page and JSON say
which step failed, name the provider by its scheme and host only, and say
what went wrong in fixed words, never in the provider's (the table in
"Getting an RPC URL" gives each). So whatever a provider writes back, even the key or
password it was sent, is not shown, and the rest of `LP2_RPC_URL`, where a
provider puts its key, is hidden wherever it appears. The host is shown:
it must be one you can share. A key in the host name itself, which few
providers use, is not hidden.

## The deployment file

`LP2_DEPLOYMENT` is a URL or a path inside the container (mount it with
`-v`). It names nothing private: a testnet publishes it for every
operator.

```json
{
 "testnet": "a name for the deployment",
 "chain_id": 421614,
 "first_block": 331292296,
 "contracts": {
  "Controller": "0x…", "Parameters": "0x…", "StakeLedger": "0x…",
  "Claims": "0x…", "TestLPT": "0x…", "MockUSDC": "0x…"
 },
 "node": {
  "job_price_usd": "0.999999", "price_unit": "fixed",
  "wei_per_usd": "1000000", "ticket_face_value": "1000000",
  "ticket_win_prob": "115792089237316195423570985008687907853269984665640564039457584007913129639934"
 },
 "sender_url": "https://…"
}
```

| Field | Is |
|---|---|
| `testnet` | The deployment's name, shown in the log |
| `chain_id` | The chain's id; the container stops if `LP2_RPC_URL` is another chain |
| `first_block` | The deployment's first block, where the explorer starts reading events |
| `contracts` | The Controller the node is given, which names the Registry, the round clock and the Broker; and Parameters, StakeLedger, Claims, test LPT and mock USDC, which it does not |
| `node` | Default price, unit, conversion rate, ticket size and win probability. [Native apps](kit/README.md#native-runners) on this testnet set their own [fixed prices](../../nodefork/README.md) |
| `sender_url` | The sender's public URL, where the node joins (`POST /join`) |

## Settings

| Variable | Is |
|---|---|
| `LP2_DEPLOYMENT` | The deployment file: a URL or a path. Required |
| `LP2_RPC_URL` | The chain's JSON-RPC URL. Required. It is kept in `/data/node/rpc-url` for the node |
| `LP2_PUBLIC_URL` | The node's URL as the sender reaches it, `http://` or `https://`. Required |
| `LP2_POLL` | Seconds between checks, 30 unless set |
| `LP2_EXPLORER_LISTEN` | Where the explorer listens inside the container, `0.0.0.0:8080` unless set |
| `LP2_LABELS` | Optional: names for accounts, which the explorer shows, as a URL or a path. Read at each start and kept in `/data/labels.kept.json`; if it cannot be read, or is not a labels file, the kept copy stays, the explorer shows the labels it had, and its pages say the labels file could not be read. The log names only a URL's scheme and host. It holds `{"scenario": "…" or null, "accounts": {"0x…": {"name": "…", "simulated": true or false}}}`; a scenario shows on every page, and `simulated` marks an account that stands in for real use |
| `LP2_FEE_SHARE` | Optional: what the node keeps of its USDC half, in millionths, from 0 to 1000000; its holders get the rest, in proportion to their bonds (R-24). Set once, by the operator key, and it counts from the round after; kept in `/data/fee-share`, so a restart never sends it again. Without it the container never sets a share, and the node keeps its whole half |
| `LP2_PUBLISH_SERVICE_URI` | Optional: `1` publishes `LP2_PUBLIC_URL` on the chain once the node has joined, so that apps can find it; `replace` does so even over a different address already published; `0`, the same as unset, publishes nothing. See "Let apps find your node" |
| `LP2_LISTEN_PORT` | Optional: the port the node listens on inside the container, when it is not the one `LP2_PUBLIC_URL` names, as behind a reverse proxy that ends HTTPS |
| `LP2_DEPLOYMENT_SHA256` | Optional: the deployment file's SHA-256, 64 lowercase hex digits. Any other file stops the container before it makes a key |
| `LP2_ACTIVATE_URL` | Optional: where to ask for sponsored test ETH for both keys (`lp2-activate`). Asked only while a key holds no ETH and no grant is recorded in `/data/activation`; an outage, a spent budget or a grant still being sent is asked again after 1 minute, doubling to 30; a refusal, such as a key granted before, is not asked again until a restart. Funding the keys yourself works at any time. Unset, nothing is asked |
| `LP2_OBSERVE` | Optional: `1` puts `lp2-observe` in front of the node on the public port, with the node on loopback port 18935. It keeps a log of the jobs served, with no request or response content, in `/data/activity.jsonl`, which the explorer shows, with the operator's view where the explorer has one. In an image without `lp2-observe` the container stops before it makes a key and says so; `0`, the same as unset, serves without it |
| `LP2_MEDIA` | Optional: `1` lists a second runner, app `media`, at `127.0.0.1:19090`, capacity 1, at the same price as the light one. The media gate, sharing the container's network, serves it (`programs/media-gate/compose.media.yml`) |
| `LP2_RUNNERS` | Optional: the operator's runners file, a path; the kit sets it to its `runners.json`. Read at each start and checked whole with `lp2-observe --check-runners`, plus the node's own ports; a valid file with runners is kept as `/data/runners.json`, and the node lists each runner at the light runner's price, `lp2-observe --runners` and the explorer read that copy. Unset, empty (`{"runners":[]}`) or refused, the node serves its built-in runners only, and the log says why a file was refused. Needs `LP2_OBSERVE=1`. See "Your own runners" |
| `LP2_CATCHUP_PAYERS` | Optional, with `LP2_CATCHUP_BROKER`: 1 or 2 payer addresses, separated by one comma with no spaces. Both set, on chain 421614 only, each check runs `lp2-catchup` with H once, after claims and withdrawals, cut off after 180 s: it redeems at most one winning ticket of those payers that the node holds back behind an earlier mined one, with at most one transaction. Set alone, not an address, more than 2, or on another chain, the container stops before it makes a key. Empty, the same as unset, never runs it. See "Ticket catch-up" in `kit/README.md` |
| `LP2_CATCHUP_BROKER` | Optional, with `LP2_CATCHUP_PAYERS`: the Broker's address the tickets are redeemed at |
| `LP2_RELAY` | Set to `0` to disable the light relay and sender join. Defaults to `1` |
| `LP2_NATIVE_PAYERS` | Comma-separated payer addresses for [native runners](kit/README.md#native-runners). Unset disables native routes |
| `LP2_NATIVE_SECRET_FILE` | File inside the container holding the node's registration secret for heartbeat runners |
| `LP2_NATIVE_RUNNERS` | File inside the container with the node's `[[Runners]]` tables. The native Compose overlay mounts `native-runners.toml` here |
| `LP2_NATIVE_GRANTS` | Private IPs, IP:port pairs or CIDRs the node may reach for runners listed in the TOML file. See the [native setup](kit/README.md#native-runners) |

## Your own runners

`LP2_RUNNERS` names a file of the operator's own single-shot apps:

```json
{"runners":[{"app":"word-count","port":19120,"capacity":1,"payers":["0x<40 hex>"]}]}
```

At each start the container copies it into `/data/runners.new` and checks
the copy with `lp2-observe --check-runners`, given the node's public and
loopback ports; it also refuses a port of the explorer, the responder or
the node's metrics. The rules are `lp2-observe`'s, so the two never
disagree: at most 8 runners, an app name `^[a-z][a-z0-9-]{0,31}$` not
ending in `-` and not reserved, a port from 19100 to 29999, capacity 1 to
8, one or more payers, no other field. A valid file becomes
`/data/runners.json`, and each runner is one more node runner:

```toml
[[Runners]]
ID = "word-count"
RunnerURL = "http://127.0.0.1:19120"
App = "word-count"
Mode = "single-shot"
Status = "ready"
Capacity = 1
HealthURL = "http://127.0.0.1:19120/health"
HealthCode = 200
[Runners.PriceInfo]   # the light runner's price
```

with `127.0.0.1:<port>` added to the node's health grants. `lp2-observe`
gets `--runners /data/runners.json`: it passes `POST /apps/<app>/app[/]`
for a listed app only, and a paid one only when the ticket's signer is one
of that app's payers. The explorer gets `--runner-port` and `--runners`
where it takes them. Without `LP2_OBSERVE=1`, or with a refused file or an
image whose `lp2-observe` cannot check one, nothing of the file is used:
the node, the observer and the explorer start as they would without it,
and the log says why. The file's text is never logged, only a valid
file's apps and ports.

`lp2-node check-runners` (in the kit, `docker compose run --rm --no-deps
node check-runners`) runs the same check with the same settings, says
what a start would list and exits 0 valid, 1 refused, 2 could not check.
It touches no key and no data.

`word-count/` is an example runner: `docker build -t lp2-word-count
programs/container/word-count`, run with `network_mode: service:<node>`
and `WORD_COUNT_LISTEN=127.0.0.1:<port>` (the kit's
`compose.word-count.yml`). `./check` beside this file tests the
entrypoint's handling of the file with stand-ins for the programs it
starts, and the example runner.

## The Compose kit

`kit/` holds the Compose kit an operator downloads: `compose.yml` runs this
image from a named volume, with the deployment file inside the kit and its
SHA-256 pinned, the node and the explorer on the host's loopback only, the
operator's `runners.json` (empty as shipped), and optional automatic HTTPS
from Caddy in front of the node, which passes the operator's own apps'
routes only while `LP2_OBSERVE` is 1. Its `README.md`
is the operator's guide. `make-kit` releases both:

```sh
programs/container/make-kit image --repo <registry>/lp2-node --tag <version> --push
programs/container/make-kit kit --version <version> --image <registry>/lp2-node@sha256:<digest> \
  --core-commit "$(git rev-parse HEAD)" --deployment <deployment file> --activate-url https://<join host>/activate \
  --labels-url https://<join host>/labels.json --out <folder>
```

Run both commands from the same clean checkout. `--core-commit` records
the full commit used for the image and kit in `kit.json` and `NOTICE`.
The publisher supplies this value. The digest identifies the image.

The second command checks that the image runs and holds every program the
entrypoint uses, and writes the kit folder, a reproducible
`lp2-node-kit-<version>.tar.gz` and its `.sha256`. Each kit is made once
per version.

## Try it on a local chain

`./dev demo container` builds this image and runs it against a local chain
with the testnet's services, kills and restarts it at three moments, and
checks every step against the chain and the independent calculator (the
repository's README).
