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
cp env.example .env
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
them. `kit.json` names the version, the image digest and the deployment
the kit is for.

## Licenses

The image runs the Livepeer 2.0 testnet programs and the unmodified
upstream node, both under the MIT License. `NOTICE` names the source of
each and the node's commit; `LICENSE` and `LICENSE.livepeer-node` are
their license texts.
