# Run a Livepeer 2.0 testnet node

This folder runs one node on the Livepeer 2.0 testnet on Arbitrum Sepolia
with Docker Compose. The node makes its own two keys, registers, receives
the testnet's grant of test LPT, bonds it, serves paid requests and claims
its rewards. Both keys need Arbitrum Sepolia ETH while the node runs.

Everything is a test network: test ETH, a mock USDC anyone can mint and
test LPT with no value. Never send real funds to the addresses it prints.

## What you need

- A Linux x86-64 machine with Docker and Docker Compose v2. The included
  relay runs on a CPU.
- A public host name for the node whose DNS points at the machine, and
  either ports 80 and 443 free on it (the kit's Caddy then holds the
  certificate) or a reverse proxy of your own that ends HTTPS.

## Start

```sh
chmod 644 deployment.json Caddyfile runners.json
cp env.example .env
chmod 600 .env
# edit .env: set LP2_HOSTNAME, then make the two choices below
docker compose up -d
docker compose logs -f node
```

Two things are off until you turn them on in `.env`:

- **Sponsored test ETH** — uncomment `LP2_ACTIVATE_URL` to request a
  one-time grant for both keys. If the service is down or its budget is
  spent, the node retries at intervals of one to 30 minutes. A refusal
  such as a previous grant stops retries until the next restart. You can
  also fund both addresses in the log yourself with Arbitrum Sepolia ETH.
  The grant is for startup. Check both balances in the local explorer
  and top up before they run out.
- **Publishing your address** — set `LP2_PUBLISH_SERVICE_URI=1` to let
  visitors find you in the gateway. The hostname stays in public chain
  history. With the default `0`, the node still shares its HTTPS address
  with the testnet sender when it joins and can receive automatic relays.

On first start the log prints the node key N and the operator key H. Once
both hold test ETH the node registers, receives its test LPT and bonds it,
then waits for the bond to count, up to one round (about 10 minutes),
before it serves. The log says what it is waiting for at each step, and
"the node is up" when it serves.

## Seeing the jobs you serve

Open **Jobs & tickets** in the local explorer to follow each paid request
from its ticket to its settlement transaction. The job result and payment
are separate. A failed request can still settle. The job log keeps no
request or response content. Logging is on unless you set `LP2_OBSERVE=0`.
The image in this kit includes the recorder. If logging is enabled and
the recorder is missing, the container stops at startup.

## Your own reverse proxy

Set `COMPOSE_PROFILES=` (empty) in `.env`, and point your proxy for
`https://<LP2_HOSTNAME>` at `http://127.0.0.1:8935`. Route only these, with
their query strings, and answer anything else with 404:

- `GET` and `HEAD` `/discovery`
- `POST` `/apps/light/app` and `/apps/media/app`, and any path below them
- only with `LP2_OBSERVE=1`: `POST` `/apps/<app>/app` and `/apps/<app>/app/`,
  where `<app>` is a lowercase name, for your own runners. Nothing below
  them. With `LP2_OBSERVE=0`, never route these: they would reach the
  node unchecked
- only with `LP2_NATIVE_PAYERS` set: `GET` and `POST`
  `/apps/<id>/app` and paths below it, `POST` `/apps/<id>/session`, `GET`
  and `POST` `/apps/<id>/session/<session>/app` and paths below it, and
  `POST` `/apps/<id>/session/<session>/stop`, and `GET` and `POST`
  `/run/<id>` and paths below it, for native runners

Leave those requests and responses unchanged, and keep no access log of
their headers or bodies. The kit's `Caddyfile` is a working example. The
node listens on the host's loopback only.

## Your explorer

<http://127.0.0.1:8080/> on the machine shows the node: its readiness, both
keys' test ETH, its stake, the jobs it served and the tickets they paid,
rewards and claims. On a remote server reach it with
`ssh -L 8080:127.0.0.1:8080 <server>`. It is never published.

## Restarts and data

The keys, the node's payment database, the job log and the logs live in
the Docker volume `lp2-node_lp2-data`. `docker compose restart`,
`docker compose down` followed by `up -d`, and a reboot all resume the same
node without asking for gas, publishing or bonding again. Never run
`docker compose down -v`: it deletes the volume and with it the node's keys.

To back up the keys: `docker compose cp node:/data/keys ./keys-backup` and
keep that folder private.

## Publishing your address

`LP2_PUBLISH_SERVICE_URI=1` publishes `https://<LP2_HOSTNAME>` on the
chain once the node has joined, so that apps can find it and send it paid
requests. Anyone can read it, and it stays in the chain's history after a
later change. To move to another host name, set the new `LP2_HOSTNAME`
and `LP2_PUBLISH_SERVICE_URI=replace` once, then set it back to `1`.

## Media

Only for an operator who runs the media capability by agreement with the
testnet. Uncomment the five media lines in `.env`: `LP2_MEDIA=1` lists a
media runner on the node, `COMPOSE_FILE` adds `compose.media.yml`, whose
gate shares the node's network, checks each paid request's proof and
forwards only valid work to your private GPU worker at
`LP2_MEDIA_UPSTREAM`. `LP2_MEDIA_SECRET_FILE` is a file on this machine
holding the shared secret, readable by uid 10002. Nothing of it is
published.

## Your own runners

Besides the built-in light relay (and media), the node can serve apps of
your own: small single-shot HTTP JSON services that you run beside it, at
the same price per job as the light relay. You list them in `runners.json`
beside `compose.yml`. The kit ships it empty, `{"runners":[]}`, which
serves the built-in runners only. The file is yours: the container reads
it at each start and never changes it.

```json
{"runners":[{"app":"word-count","port":19120,"capacity":1,"payers":["0x<40 hex>"]}]}
```

- `app`: the name apps call it by, `POST https://<LP2_HOSTNAME>/apps/<app>/app`.
  Lowercase letters, digits and `-`, starting with a letter and not ending
  with `-`, at most 32. These are reserved: light, media, chat,
  hello-world, relay, runner, frame, metadata, classification, hello,
  discovery.
- `port`: where your runner listens on the node's loopback, 19100 to
  29999, one port per runner.
- `capacity`: jobs at once, 1 to 8.
- `payers`: the only payer addresses whose tickets may run this app. Any
  other payer may ask the price, and is refused before the node or your
  runner sees the job. Not the zero address, none twice.

At most 8 runners. Any other field, a wrong type or a duplicate refuses
the whole file. A runner is a container that shares the node's network
(`network_mode: "service:node"`), listens on `127.0.0.1:<port>` only,
answers `GET /health` with 200 and a job at `POST /`, and publishes no
port. Your own runners need the job log, `LP2_OBSERVE=1` (the default):
it is what checks each payer, and Caddy passes your apps' routes to it
only then.

Use only services you trust in the node's network. They can reach its
private ports. For a model you already host elsewhere, run a small adapter
on this loopback port and keep its credentials separate. Only the adapter
should know how to reach the model. Keep private keys, access tokens and
worker URLs out of `runners.json`. Listing a service on your node does not
oblige any gateway to pay for it. Each gateway chooses the apps, nodes and
capacities it accepts.

**The example: word-count.** `compose.word-count.yml` runs a small
counter from `word-count/` (Python's standard library, on a pinned
image). It answers `{"text":"Livepeer works now"}` with
`{"words":3,"characters":18}`, keeps nothing, holds no key and has no
volume. To serve it:

1. In `.env`, uncomment `COMPOSE_FILE=compose.yml:compose.word-count.yml`
   (with media too: `compose.yml:compose.media.yml:compose.word-count.yml`).
2. List it in `runners.json` with your payers, at port 19120 (or the
   `LP2_WORD_COUNT_PORT` you set).
3. Check, then apply, as below. Compose builds it on the first `up`.

**Change the file, check it, apply it.** Edit a copy and move it into
place, so a half-written file is never read:

```sh
cp runners.json runners.json.new
# edit runners.json.new
chmod 644 runners.json.new
mv runners.json.new runners.json
docker compose run --rm --no-deps node check-runners &&
  docker compose up -d --force-recreate
docker compose logs node | grep runner
```

`check-runners` reads `runners.json` with your current settings and says
`valid: the node will list …` (exit 0) or `refused: <why>` (exit 1). It
touches no key and no data. `--force-recreate` makes the node read the new
file and makes every runner sharing its network again with it; a plain
`docker compose restart` keeps reading the file as it was when the
container was made. The log then says `your runner <app>: …` for each, and
whether the node lists it yet: a runner is listed once its `GET /health`
answers. A file refused at start is never served in part: the log says
`your runners are NOT served` and why, and the node serves its built-in
runners as before. To remove the example, first run
`docker compose rm -sf word-count` while its Compose file is still selected.
Remove the entry from `runners.json`, take `compose.word-count.yml` out of
`COMPOSE_FILE`, then check and apply. Use the same steps for other sidecars.
To rename a runner that still uses the same service, edit its app name,
check and apply. Gateways need to approve the new name.

Keys and data stay in the `lp2-data` volume through all of this. Never
`docker compose down -v`. A new kit version comes in a new folder: copy
your `.env` and `runners.json` into it.

## Native runners

Off unless you set `LP2_NATIVE_PAYERS`. Native runners are unchanged
Livepeer runners: they register with the node the way the node's own
documentation describes, through its heartbeat with the node's runner
registration secret, or as `[[Runners]]` tables in a standard
`runners.toml`. They need no entry in `runners.json`. A runner's route ID
(such as `r-a_2`) and its app name (such as `media/ffmpeg-info`) are the
node's, as its discovery lists them.

1. Make the registration secret once, in this folder, which stays yours
   alone: `(umask 077; openssl rand -hex 32 | tr -d '\n' >native-runner.secret)`,
   then `chmod 644 native-runner.secret` and `chmod 700 .`.
2. In `.env`: `COMPOSE_FILE=compose.yml:compose.native.yml` (add the
   media and word-count files when you use them),
   `LP2_NATIVE_SECRET_FILE=./native-runner.secret`, and
   `LP2_NATIVE_PAYERS=0x…`, the payer addresses whose tickets may pay for
   native work, separated by commas.
3. Attach runners:
   - **Through the heartbeat.** A runner container with
     `network_mode: "service:node"` mounts the `lp2-native-runner` secret
     and registers at `http://127.0.0.1:18935` (the node's loopback; the
     log's `ports:` line names it). `compose.native.yml` shows the
     agent-apps tool-app this way: `ORCH_URL=http://127.0.0.1:18935`,
     `ORCH_SECRET` read from the secret, `ADAPTER_URL` on loopback.
   - **In `native-runners.toml`.** `[[Runners]]` tables as in the node's
     `runners.example.toml`, with `RunnerURL` and `HealthURL` on
     `127.0.0.1` or on a private address you grant.
   - **On another Docker network or host.** Set `LP2_NATIVE_GRANTS` to
     their private IPs, `IP:port` or CIDRs (at least /8), and list them in
     `native-runners.toml`. The heartbeat stays on the node's loopback:
     a runner elsewhere is listed by its table, not by its heartbeat.
4. [Compare prices for your app](https://v2.dopenodes.com/testnet?prices=1).
   Set your own fixed price per call or session in your runner. For the
   tool adapter, set `price_usd` per tool. In a runners file, set the
   following lines inside each runner's table.

   ```toml
   [Runners.PriceInfo]
   Price = 2.75
   Currency = "USD"
   Unit = "fixed"
   ```

   The gateway sponsors 0.000002 through 10 test USDC, with up to six
   decimal places. One paid session covers all requests in that session.
   Existing `0.999999` settings still pay one test USDC. Test funds have
   no cash value. The amount shown is the total before the network split.
   Higher prices are possible with your own payer. The hosted gateway
   and the optional ticket catch-up helper both stop at 10 test USDC.
5. After a price change, restart the adapter or, for a runners file,
   run `docker compose restart node`. Check the new offer in the gateway
   once discovery refreshes. Keep the same app name across nodes so
   visitors can compare them.

Paid requests reach the node only when their one ticket is signed by a
payer in `LP2_NATIVE_PAYERS` and made out to your node; the price request
(402) is answered to anyone, with nothing of the request passed on. Public
routes are `GET|POST /apps/<id>/app[/<path>]` for a single-shot app, and
for a persistent one `POST /apps/<id>/session` (paid), its requests at
`GET|POST /apps/<id>/session/<session>/app[/<path>]` and
`POST /apps/<id>/session/<session>/stop`. Registration, runner callbacks
and the node's other routes are never public. Each paid job and session
is a line in the job log, kind `runner`, by app name and route ID, with no
content.

Use the default routes above for the hosted gateway. Other clients may
also support the node's `Proxy` option. A single-shot app with it is listed
at `/run/<id>`, which is served as its job route. A persistent app's paid
reservation then answers with an `app_url` at `/run/<proxy>`, which is
served as that session's requests. Two other features of the node are not
served: a proxy a runner makes later through its callback, and trickle
channels (`/ai/trickle/`). A runner that hands a caller either URL has it
refused with 404 after the reservation was paid, so use neither here.

With `LP2_RELAY=0` the node has no app `light`, and without `LP2_MEDIA`
none `media`. A native runner may then take either ID, and it is served as
any native app, to `LP2_NATIVE_PAYERS` only.

`LP2_RELAY=0` turns off the built-in light relay and the join to the
testnet's sender, so the node serves native runners alone. It still
registers, publishes its address when asked and claims.

## Ticket catch-up

Off unless you set both `LP2_CATCHUP_PAYERS` and `LP2_CATCHUP_BROKER`.

**Why it exists.** The upstream node redeems a payer's winning tickets one
at a time: it holds a payer's next winning ticket until the previous one,
already mined, is final. On Arbitrum Sepolia that can take longer than a
ticket stays valid, so a held ticket can expire unpaid. With catch-up on,
the operator key H checks, once per check, whether one of those held
tickets can still be redeemed, and if so redeems it itself.

**How to turn it on.** In `.env`, set `LP2_CATCHUP_PAYERS` to the one or
two payer addresses whose tickets may be caught up, separated by one comma
with no spaces, and `LP2_CATCHUP_BROKER` to the Broker's address. Choose
the payers yourself: they are never taken from labels or any other
source. Setting only one of the two, or a value that is not an address,
stops the node at start, before it touches its keys, and says which. It
runs only on Arbitrum Sepolia (chain 421614) and the image must include
`lp2-catchup` (this kit's image does).

**Gas.** Each check reads the node's payment database (read-only) and the
chain, and sends nothing unless a ticket qualifies: a winning ticket of a
listed payer, held behind a mined one, at least 40 blocks old, with every
on-chain identity, term and limit matching. Then it sends at most one
transaction, from H with a capped gas limit, so H's test ETH pays for it.
A check that takes over 3 minutes is cut off, logged and tried again at
the next one; claims and withdrawals go on as before.

**Privacy.** The payer addresses stay in your `.env`; the log names only
how many there are. A redemption is a public transaction from H, like the
node's own, naming the ticket and its payer. The payment database is only
read, never changed, and the node itself is not touched.

**A race.** If the node's earlier ticket becomes final at the same moment,
the node and H can both submit the same ticket. The second transaction
reverts and its gas is spent. The Broker pays a ticket once, and only to
the node it was made out to, whoever submits it, so nothing is paid twice.

## Checking this kit

`SHA256SUMS` lists every file of the kit; `sha256sum -c SHA256SUMS` checks
them, as shipped: `runners.json` differs once you edit it. `kit.json` names the version,
image digest, deployment and upstream `node_commit`. When the publisher
supplies the build's `core_commit`, `NOTICE` links to that source. A null
value means the build commit was not supplied.

## Licenses

The image runs the Livepeer 2.0 testnet programs and the upstream node
with a patch for per-app fixed tickets, both under the MIT License. `NOTICE` names the source of
each and the node's commit; `LICENSE` and `LICENSE.livepeer-node` are
their license texts.
