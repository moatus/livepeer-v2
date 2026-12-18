# Run a Livepeer 2.0 testnet node

This folder runs one node on the Livepeer 2.0 testnet on Arbitrum Sepolia
with Docker Compose. The node makes its own two keys, registers, receives
the testnet's grant of test LPT, bonds it, serves paid requests and claims
its rewards, with nobody acting once its keys hold test ETH.

Everything is a test network: test ETH, a mock USDC anyone can mint and
test LPT with no value. Never send real funds to the addresses it prints.

## What you need

- A machine with Docker and Docker Compose, where the node can run for days.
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

- **Sponsored test ETH** (`LP2_ACTIVATE_URL`, commented out). Uncommented,
  the node asks once for a limited grant of test ETH for both its keys;
  while the service is down or its budget is spent it asks again, from
  every minute up to every 30, and a refusal (such as a key granted
  before) is not asked again until the next restart. Left commented out,
  fund both addresses the log prints yourself from any Arbitrum Sepolia
  faucet, which also always works with the grant.
- **Publishing your address** (`LP2_PUBLISH_SERVICE_URI=0`). Until you set
  it to `1`, no app can find your node, so it serves no paid jobs even
  once it is up. See "Publishing your address" below.

On first start the log prints the node key N and the operator key H. Once
both hold test ETH the node registers, receives its test LPT and bonds it,
then waits for the bond to count, up to one round (about 10 minutes),
before it serves. The log says what it is waiting for at each step, and
"the node is up" when it serves.

## Seeing the jobs you serve

With `LP2_PUBLISH_SERVICE_URI=1` and the node up, apps send it paid
requests, and each job it serves appears in your explorer (below) with the
ticket that paid it. The job log keeps no request or response content. It
is on unless you set `LP2_OBSERVE=0`; the image the kit names always holds
it, and an image without it stops at start rather than serve without it.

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

## Checking this kit

`SHA256SUMS` lists every file of the kit; `sha256sum -c SHA256SUMS` checks
them. `kit.json` names the version, the image digest and the deployment
the kit is for.
