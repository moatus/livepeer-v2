"""The live world: a scenario on a fresh local testnet, through the real doors.

It deploys the full local system as the demo does (deployments/full-local.json,
demo/common.py) and starts one unmodified orchestrator per node, one signer per
app, the on-chain directory, the keeper and the explorer (or, given an
explorer already running, tells it the chain instead: start_explorer). The
round's steps are play.py's; each method below gives its step's detail.

No list of orchestrators is written for any app, signer or directory. Each
node publishes its address on the Registry (setServiceURI, from its own
key) once its offers are up, and clears it once it has none; the pinned
on-chain directory walks the Registry's listing and serves what each
listed node's own discovery answers, and every app reads that.

Each app is Builder Core embedded, with a selection policy that offers only the
node its act names and that reads the directory only when the run asks
it to, never on a timer; with via = "inference_gateway" it is the unmodified
inference gateway as its own process (gateway_app.py). Every offer is a runner
that registers with its node by heartbeat: the unchanged hello-world example,
started by the simulator's launcher (hello.py). Rounds are the chain's: the
keeper starts each one once its blocks have passed. A round's entry, jobs and
acts all happen in its chain round: work that runs into the next stops the run,
so none is recorded under the wrong one.

This is the one module of the simulator that starts processes or reads the
chain; the others take what it reads.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import gateway_app
import record
import scenario
import upstream
from world import ACTS, OFFER_ACTS, VALIDATOR_ACTS, Job, NodeView, OfferView, RoundRead, StakeAct, Tally, View, \
    addressing, fails, mined_outcome

sys.path.insert(0, str(upstream.ROOT / "demo"))
import common as c  # noqa: E402

DEPLOYMENT = scenario.DEPLOYMENT  # the deployment the reader holds every offer to
c.use(DEPLOYMENT)
# The run's processes, keys and logs: the demo's layout, in the simulator's cache.
c.RUN = upstream.CACHE / "live"
c.RPC_FILE = c.RUN / "rpc-url"

# Each runner a scenario's capability may name: the example app and the path a job calls.
RUNNERS = {"hello-world": ("hello-world/runner.py", "/hello"),
           # The demos' model server, reached by a gateway app's calls only (gateway_app.py).
           scenario.GATEWAY_RUNNER: (None, "/v1/chat/completions")}
# Accounts the run makes for itself; a participant may not take their names.
CLOSED_PORT = "gateway/no-batteries"  # where nothing listens: the gateways' Batteries address
RESERVED = {"deployer", "Treasury", "Keeper", "G", "Upgrader", "Pauser", "Claims", "StakeLedger"}
# seconds between an app's own reads of discovery: past any run, so an app reads
# it only when the run asks (refresh_engines). Every app polling each second
# took most of a round's time from its jobs at 100 apps.
ENGINE_READS_S = 24 * 3600
OFFERS_WAIT = 60   # seconds: the most a runner's registration or leaving, or a node's address, should take to reach every app
# The on-chain directory's reload of the Registry's listing and its probe of
# each node: 1 s each, in place of its defaults of an hour and 5 minutes, so a
# publication or clear shows within a round. Its other settings are its own.
DIRECTORY_INTERVAL = "1s"
SERVICE_URI = "setServiceURI(address,string)"
ROUND_WAIT = 240   # seconds: the most a round of 50 one-second blocks should take to end
EXPLORER_WAIT = 120  # seconds: the most the run waits for the explorer's figures, its take-up or any answer from it
# The flag the explorer is started with for each value of the network it reads: what a run given an explorer
# writes into its status file instead, under the same names (simulator/run --explorer).
EXPLORER_FLAGS = {"rpc_url": "--rpc-url", "first_block": "--first-block", "controller": "--controller-address",
                  "parameters": "--parameters-address", "stake_ledger": "--stake-ledger-address",
                  "claims": "--claims-address", "usdc": "--usdc-address", "lpt": "--lpt-address", "labels": "--labels"}
PROGRESS_EVERY = 30  # seconds: how often a long setup stage says how far it has got
NOTICE = 7         # rounds: a change announced in round A counts from A + 7 (R-25)
MOST_ROUNDS = 840  # the longest unbonding period or reward delay (R-25)
FIRST_PORT = 100   # the run's own ports start this far above the base, past the demo's
PORT_LIMIT = 32768  # the first port of the machine's ephemeral range: every port lies below it
SETUP_AT_ONCE = 32  # accounts whose setup is sent at once, and the deployer's sends in flight
ACTING = 16        # participants whose acts on stake are sent at once
REWARD_CUT_SET = "RewardCutSet(address,uint256,uint256)"
FEE_SHARE_SET = "FeeShareSet(address,uint256,uint256)"
CLAIMED = "Claimed(address,uint256,address,uint256,uint256,uint256,uint256)"
PARTS_WITHDRAWN = "PartsWithdrawn(address,address,uint256[],uint256)"
SHARES_MINTED = "RoundSharesMinted(uint256,uint256,uint256)"
VALIDATOR_PAID = "ValidatorPaid(uint256,address,address,uint256,uint256,uint256)"
VOTED = "Voted(address,address,uint256,uint256)"
# The validator role's acts, as Scores takes them (R-11, R-13), sent as the validator's own key.
SCORES = {"opt-in": "optIn(address)", "vote": "vote(address,address,uint256)"}
SEND_TRIES = 5  # a vote's send, when the node's own transaction took its nonce
MINT_WAIT = 60  # seconds: the keeper mints a round's shares once it has started the next
# A test fault, never set by a scenario file: LP2_SIMULATOR_TEST_FAULT=advertise-at-price:<node>/<capability>
# has that node advertise that offer at exactly its price, not one less, so a job
# sends one ticket more than its price: the run must end SETTLED_OVER_BOOKED.
TEST_FAULT = "LP2_SIMULATOR_TEST_FAULT"
STAND_INS = ("An earmark of one ticket face for each node, beside the budget",
             "The hello-world runner example serves every capability, one runner for each offer",
             "Each offer's runner is started by the simulator's launcher, which wraps the gateway SDK's register_runner"
             " at run time to give it the offer's capability as its app id, its price and its capacity; no upstream"
             " file is changed",
             "A node advertises each price one micro-USDC below its whole ticket faces, so a job sends exactly that"
             " many tickets",
             "cost_micro_usdc, the file's assumed cost of a job",
             "Builder Core with no usage source: its cost record stays pending",
             "The on-chain directory reloads the Registry's listing and probes each listed node every second"
             f" (--directory-interval {DIRECTORY_INTERVAL}, --refresh-interval {DIRECTORY_INTERVAL}), not at its"
             " defaults of an hour and five minutes, so a publication or a clear shows within a round",
             "The on-chain directory probes loopback addresses only (--grants 127.0.0.1): every node's published"
             " address is on this machine")


def wait(what: str, ready, seconds: float, every: float = 1.0, until: float | None = None):
    """Poll ready() until it answers, for `seconds`, or until the deadline
    `until` (time.monotonic()) that several waits of one step share. An
    answer first seen past the deadline is too late, and no sleep runs past
    it, so a wait ends by its deadline plus one call of ready()."""
    end = time.monotonic() + seconds if until is None else until
    while time.monotonic() < end:
        got = ready()
        if got and time.monotonic() <= end:
            return got
        time.sleep(max(0.0, min(every, end - time.monotonic())))
    raise c.Failed(f"timed out waiting for {what}: {seconds:.0f} s"
                   + (" for the whole step" if until is not None else ""))


# seconds: one read of the directory's /discovery, on this machine, while a step's deadline runs
DIRECTORY_READ = 2


def get_json(url: str, timeout: float = 10):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read())
    except (urllib.error.URLError, ConnectionError, OSError, ValueError):
        return None


class ExplorerStopped(c.Failed):
    """The explorer the run was given gave no answer for EXPLORER_WAIT: the
    run cannot take its figures, so it ends INCOMPLETE however far it got."""


class Count:
    """A setup stage's steps as they finish, said every PROGRESS_EVERY seconds
    while the stage lasts: at a hundred apps and more it takes minutes, and no
    stretch of setup passes a minute without a line."""

    def __init__(self, say, line):
        self.say, self.line, self.done, self.lock, self.over = say, line, {}, threading.Lock(), threading.Event()
        self.told = False

    def add(self, what: str) -> None:
        with self.lock:
            self.done[what] = self.done.get(what, 0) + 1

    def __enter__(self):
        def tell():
            while not self.over.wait(PROGRESS_EVERY):
                with self.lock:
                    done = dict(self.done)
                self.say(self.line(done))
                self.told = True
        self.teller = threading.Thread(target=tell, daemon=True)
        self.teller.start()
        return self

    def __exit__(self, *_):
        self.over.set()
        self.teller.join()
        if self.told:  # where the stage got to, once it ends, after lines that said it was under way
            self.say(self.line(dict(self.done)))


class Setup:
    """A live run's setup, from its ports to its first round: whenever it
    has said nothing for PROGRESS_EVERY seconds, a line that names the stage
    under way and how long it has taken. Several stages take a minute or more
    at a hundred apps (the keys, the deployment, starting the nodes and the
    apps, the waits), and no stretch of setup passes a minute without a line.
    A stage named None says its own count (set_up's)."""

    def __init__(self, say):
        self.told, self.cond = say, threading.Condition()
        self.last = self.since = time.monotonic()
        self.what: str | None = None
        self.over = False

    def say(self, line: str) -> None:
        with self.cond:
            self.last = time.monotonic()
        self.told(line)

    def now(self, what: str | None) -> None:
        with self.cond:
            self.what, self.since = what, time.monotonic()
            self.cond.notify()

    def __enter__(self):
        def tell():
            while True:
                with self.cond:
                    while not self.over and (self.what is None or time.monotonic() - self.last < PROGRESS_EVERY):
                        self.cond.wait(None if self.what is None else PROGRESS_EVERY - (time.monotonic() - self.last))
                    if self.over:
                        return
                    line = f"  setup: {self.what}, {time.monotonic() - self.since:.0f} s so far"
                self.say(line)
        self.teller = threading.Thread(target=tell, daemon=True)
        self.teller.start()
        return self

    def __exit__(self, *_):
        with self.cond:
            self.over = True
            self.cond.notify()
        self.teller.join()


def test_fault(s: scenario.Scenario) -> tuple[str, str] | None:
    """The (node, capability) LP2_SIMULATOR_TEST_FAULT names, or None when it is unset."""
    value = os.environ.get(TEST_FAULT, "")
    if not value:
        return None
    kind, _, target = value.partition(":")
    node, _, capability = target.partition("/")
    if kind != "advertise-at-price" or not any(o.name == node and any(x.capability == capability for x in o.offers)
                                               for o in s.orchestrators):
        raise scenario.ScenarioError(scenario.UNKNOWN_NAME, value, f"{TEST_FAULT} names no fault of an offer in the file")
    return node, capability


def run_out(argv: list[str]) -> tuple[str, str]:
    """A helper program's standard output and its errors."""
    import subprocess
    done = subprocess.run(argv, capture_output=True, text=True)
    return done.stdout.strip(), done.stderr.strip()


def errors() -> dict[str, str]:
    """Each refusal code the contracts' interfaces declare, by its selector."""
    import re
    out = {}
    for path in (upstream.ROOT / "contracts" / "interfaces").glob("*.sol"):
        for name, params in re.findall(r"^\s*error (\w+)\(([^)]*)\);", path.read_text(), re.M):
            types = ",".join(p.split()[0] for p in params.split(",") if p.strip())
            out[c.sel(f"{name}({types})")[:10]] = name
    return out


def reverted_with(tx: str) -> tuple[str, str | None, str]:
    """What came of a mined transaction whose sender reported it reverted:
    world.mined_outcome of its receipt and its trace, and what the trace
    shows, in a line. The trace is kept in the run's logs."""
    got = c.receipt(tx)
    trace = c.rpc("debug_traceTransaction", [tx, {"tracer": "callTracer"}])
    (c.RUN / "logs" / f"reverted-{tx}.json").write_text(json.dumps(trace, indent=1))
    outcome, code = mined_outcome(got["status"] == "0x1", trace, errors())
    used = int(got["gasUsed"], 16)
    limit = int(c.rpc("eth_getTransactionByHash", [tx])["gas"], 16)
    return outcome, code, f"{tx} reverted ({trace.get('error')}), gas {used:,} of {limit:,}"


def answers(items: list[tuple[str, str, tuple]]) -> list[list[int]]:
    """eth_call each (contract, signature, args) at the newest block: every word of each answer."""
    got = c.rpc_batch([("eth_call", [{"to": to, "data": c.calldata(sig, *args)}, "latest"]) for to, sig, args in items])
    out = []
    for a, item in zip(got, items):
        if "error" in a:
            raise c.Failed(f"eth_call {item[1]}: {a['error']}")
        out.append([int(a["result"][2 + i:66 + i], 16) for i in range(0, len(a["result"]) - 2, 64)])
    return out


def layout(s: scenario.Scenario, base: int) -> dict[str, int]:
    """The run's own ports, from the file, beside the demo's below base + 100:
    from base + 100 two per orchestrator (its node and metrics), then two per
    app (its signer and metrics), then the directory and one runner for each offer
    a node may make, its offers' and may_offer's. The
    whole layout must lie below PORT_LIMIT, under the ephemeral range, or the
    run is refused before anything starts. With gateway apps, last, one port
    for each one's gateway and one where nothing listens, which they are given
    as Batteries' address."""
    ports, at = {}, base + FIRST_PORT
    for o in s.orchestrators:
        ports[f"orch-{o.name}"], ports[f"orch-{o.name}/metrics"] = at, at + 1  # no name holds a /
        at += 2
    for a in s.apps:
        ports[f"signer-{a.name}"], ports[f"signer-{a.name}/metrics"] = at, at + 1
        at += 2
    ports["sim-discovery"] = at
    at += 1
    for o in s.orchestrators:
        for x in o.offers + o.may_offer:
            ports[f"offer-{o.name}-{x.capability}"] = at
            at += 1
    for a in s.gateway_apps:
        ports[f"gateway-{a.name}"] = at
        at += 1
    if s.gateway_apps:
        ports[CLOSED_PORT] = at  # no name holds a /, so no app's port can take this key
        at += 1
    last = at - 1
    if last >= PORT_LIMIT:
        raise c.NotRun(f"the file needs {last + 1 - base} ports from LP2_DEMO_PORT_BASE {base}, to {last}: a port at"
                       f" {PORT_LIMIT} or above may be taken by an outgoing connection; set a lower base")
    return ports


def at_once(do, items) -> None:
    """`do` for each item, SETUP_AT_ONCE at a time: for items that are each
    one account's, whose transactions do not depend on one another."""
    with ThreadPoolExecutor(SETUP_AT_ONCE) as pool:
        list(pool.map(do, items))


def send_in_order(who: str, sends: list[tuple[str, str, tuple]], count: Count | None = None) -> None:
    """One account's transactions in the order given, without waiting for
    each to be mined: each takes the next nonce, they are sent at once, and
    then every receipt is read. Each fee is well above the chain's price, so
    blocks filled by them cannot leave one behind. `count`, when given, counts
    each one "sent" and then "mined"."""
    if not sends:
        return
    nonce = int(c.rpc("eth_getTransactionCount", [c.ADDR[who], "pending"]), 16)
    price = str(10 * int(c.rpc("eth_gasPrice", []), 16))

    def one(item: tuple[int, tuple[str, str, tuple]]) -> str:
        i, (to, signature, args) = item
        out = c.sh(["cast", "send", "--async", "--rpc-url", c.RPC, "--private-key", c.KEY[who], "--nonce", str(nonce + i),
                    "--gas-price", price, to, signature, *map(str, args)])
        if count:
            count.add("sent")
        return out.strip().splitlines()[-1]
    with ThreadPoolExecutor(SETUP_AT_ONCE) as pool:
        txs = list(pool.map(one, enumerate(sends)))
    for tx, (_, signature, _) in zip(txs, sends):
        if c.receipt(tx, timeout=ROUND_WAIT)["status"] != "0x1":
            raise c.Failed(f"{who}'s {signature} {tx} reverted")
        if count:
            count.add("mined")


def fund(payer: str, deposit: int, earmark: int, node: str) -> None:
    """lp2-fund as the payer: a deposit and an earmark for the node from the
    mock USDC it holds (as the demo's fund does, without its mint)."""
    c.sh([str(c.RUN / "bin" / "lp2-fund"), "--rpc-url", c.RPC, "--keystore-file", str(c.RUN / "keys" / payer / payer),
          "--keystore-password-file", str(c.RUN / "pw"), "--controller-address", c.C["Controller"],
          "--usdc-address", c.C["MockUSDC"], "--deposit", str(deposit), "--earmark", str(earmark), "--node", c.ADDR[node]])


def usd(micro: int) -> str:
    """micro-USDC as the runner file's USD price, exactly."""
    return f"{micro // 10**6}.{micro % 10**6:06d}"


# What the unmodified node answers, with HTTP 503, when it refuses a paid
# single-shot job for capacity: its reservation of a runner slot, or its
# admission of the request, both before it receives the payment.
CAPACITY_REFUSALS = ("runner at capacity", "session capacity reached", "server busy")

# The pinned node's own answers to a signed single-shot job, as (HTTP status,
# its body's "error"), by whether it had received the payment
# (orchestrator/payment.go, proxyPaidSingleShot and paidReceipt; http.go's
# admission). Before: its admission, its reading of the challenge, its
# reservation of a runner slot, and payment.Receive refusing the payment.
BEFORE_RECEIPT = frozenset({(503, e) for e in CAPACITY_REFUSALS} | {
    (403, "payment challenge not found"), (403, "invalid segment credentials"),
    (404, "runner unavailable"), (409, "app registration changed; request a new payment challenge"),
    (503, "runner price unavailable"), (409, "session already exists or invalid"),
    (409, "runner price changed; request a new payment challenge"),
    (404, "payment challenge not found"), (403, "invalid payment")})
# After payment.Receive took it: the session's start. (Its 402s, before and
# after, Builder Core reads as a new challenge, so they do not reach here.)
# And the simulator's own launcher's failure of a job (hello.py): the node
# calls the runner only after payment.Charge, and only that launcher gives it.
LAUNCHER_FAILED = (500, "failed by the simulator after the node received the payment")
AFTER_RECEIPT = frozenset({(404, "session ended during payment"), LAUNCHER_FAILED})
# A signed attempt whose failure settles neither way: it books 0 (formats/README.md, "Booking").
UNRESOLVED = "payment_unresolved"


def node_answer(failure) -> tuple[int, str] | None:
    """The node's own answer in what Builder Core kept of a failure: its
    status and its body's "error", or None when the body is not one."""
    if failure is None or failure.status_code is None or not failure.body:
        return None
    with contextlib.suppress(ValueError, AttributeError):
        error = json.loads(failure.body).get("error")
        return (failure.status_code, error) if isinstance(error, str) else None
    return None


def outcome_of(job, price: int) -> dict:
    """What came of a job Builder Core ran: succeeded, or refused with its
    failure kind; what it booked; and, for a refusal, what Builder Core
    reported of it. A job books its price only on evidence that the node
    received its payment: it succeeded with a payment signed, or the node
    answered one of its AFTER_RECEIPT answers. A signed attempt the node
    answered from BEFORE_RECEIPT books 0, `no_capacity` for the node's
    capacity refusal; any other signed failure books 0 as `payment_unresolved`
    (formats/README.md, "Booking")."""
    paid = any(a.payment_sent for a in job.attempts)
    failure = job.failure
    code = None if job.state == "succeeded" else (failure.kind if failure else job.state)
    said = node_answer(failure)
    received = paid and (code is None or said in AFTER_RECEIPT)
    if code == "refused" and said in BEFORE_RECEIPT and said[1] in CAPACITY_REFUSALS:
        code = "no_capacity"
    elif paid and not received and said not in BEFORE_RECEIPT:
        code = UNRESOLVED
    return {"outcome": "succeeded" if code is None else "refused", "code": code,
            "booked_micro_usdc": price if received else 0,
            "evidence": None if code is None else
            f"{failure.kind if failure else job.state}, HTTP {failure.status_code if failure else None},"
            f" {(failure.body or '').strip() if failure else ''}, payment signed {paid}"}


# The node the job being run names: one value for each job's task, so the jobs
# one app sends at once each keep their own.
NODE: contextvars.ContextVar[str | None] = contextvars.ContextVar("node", default=None)


class OnlyNode:
    """Builder Core's selection policy: only the runners of the node the job
    being run names (NODE, set by on_node)."""

    def order(self, candidates, request):
        return [r for r in candidates if r.orchestrator_url == NODE.get()]


async def on_node(url: str, run):
    """Await run() with Builder Core held to the node at `url`, in this task only."""
    NODE.set(url)
    return await run()


class LiveWorld:
    keeper_due: tuple[int, int] | None = None  # a stopped keeper: (its fault's index, the block it starts at)
    explorer_due: tuple[tuple[int, int], ...] = ()  # ended rounds whose explorer figures are not read: (chain round, its end block)
    explorer = ""  # the address of the explorer the run reads: its own, or the one it was given
    # An explorer already running to read instead of starting one (simulator/run --explorer): its address, the run's
    # name (its record folder's), and what tells that explorer the run's network (the status file).
    given: tuple[str, str, object] | None = None
    gateways: dict = {}  # each gateway app's gateway (gateway_app.GatewayApp), once started

    def __init__(self, s: scenario.Scenario, say=print):
        self.s, self.say = s, say
        for name in self.names():
            if name in RESERVED:
                raise scenario.ScenarioError(scenario.DUPLICATE_NAME, name, "the run's own account has this name")
        for capability, runner in s.capabilities.items():
            if runner not in RUNNERS:
                raise scenario.ScenarioError(scenario.UNKNOWN_NAME, capability, f"no runner is named {runner}")
        if s.gateway_apps and s.faults:
            raise scenario.ScenarioError(scenario.SCENARIO_UNREADABLE, s.gateway_apps[0].name,
                                         "a live run of a gateway app with [[faults]] is not built")
        self.gateways = {}
        self.at_price = test_fault(s)
        self.loop = asyncio.new_event_loop()
        self.stack = contextlib.AsyncExitStack()
        self.engines: dict[str, tuple] = {}
        self.chain_round = 0
        self.ended_block = 0
        self.public: tuple[int, dict] | None = None   # (chain round, the nodes as anyone sees them)
        self.delays: dict[int, int] = {}              # the reward delay in force for each earning round
        self.explorer_reads: list[tuple[int, dict]] = []  # read and not yet given to the record
        self.parts_final: dict[tuple[str, str, int], tuple[int, bool]] = {}  # (holder, node, claimed round): a part that cannot change
        self.bb: dict | None = None                   # run.json's buyback, with buys on schedule
        self.market_read: dict | None = None          # the round's market step, for its read
        self.offers: dict[str, dict[str, tuple[int, int]]] = {}  # each entered node's offers in force: (price, capacity)
        self.tally = Tally([o.name for o in s.orchestrators])  # what a validator observes, from the apps' outcomes
        self.node_jobs: dict[str, int] = {}           # each node's jobs so far this round, for its failure draws
        self.validating = any(o.validator for o in s.orchestrators)
        self.votes: dict[str, dict[str, int]] = {o.name: {} for o in s.orchestrators if o.validator}
        self.down: dict[int, dict] = {}               # each fault's index in the file: what was seen of it
        self.published: dict[str, str] = {}           # each node's address published on the Registry
        self.moved = False                            # offers changed since every app last saw them

    # --- setup ----------------------------------------------------------------

    def ports(self) -> None:
        c.PORT.update(layout(self.s, c.BASE))
        self.say(f"  ports {c.BASE} to {max(c.PORT.values())}: a run at the same time as this one, from another checkout,"
                 " sets LP2_DEMO_PORT_BASE above the last")

    def url(self, node: str) -> str:
        return f"http://127.0.0.1:{c.PORT[f'orch-{node}']}"

    def start(self) -> dict:
        """Start everything; what run.json records of it. While it does, its
        lines go through a Setup, which says a line whenever it has been
        silent for PROGRESS_EVERY seconds."""
        told = self.say
        with Setup(told) as self.setup:
            self.say = self.setup.say
            try:
                return self.start_all()
            finally:
                self.say = told

    def start_all(self) -> dict:
        s, now = self.s, self.setup.now
        self.ports()
        now("building the node and the run's own programs")
        c.open_log()
        gateways = bool(s.gateway_apps)
        c.preflight(["chain", *([] if self.given else ["explorer"]), "sim-discovery", *(["model"] if gateways else []),
                     *[k for k in c.PORT if k.startswith(("orch-", "signer-", "offer-", "gateway-"))],
                     *([CLOSED_PORT] if gateways else [])], docker=gateways)
        node_bin = self.node_bin = c.fetch_node()
        c.build_ours()
        self.runner_source = upstream.source("runner_examples")
        directory = upstream.directory()
        if gateways:
            now("making the inference gateway's environment and starting the tiny model's server")
            self.gateway_python = upstream.gateway_environment()
            c.start_model(c.fetch_model())
            self.say(f"  the tiny model's server on port {c.PORT['model']}; the inference gateway at"
                     f" {upstream.PINS['inference_gateway'][1][:12]}")
        now("starting the local chain")
        c.start_chain()
        pw = self.pw = c.RUN / "pw"
        pw.write_text(os.urandom(16).hex())
        pw.chmod(0o600)
        self.secret = c.RUN / "bootstrap-secret"  # what a runner registers with its node by
        self.secret.write_text(os.urandom(12).hex())
        self.secret.chmod(0o600)
        self.keys = {}
        authority = ["G"] if s.deployment or s.announcements else []  # Parameters' authority, to announce
        keyed = ("deployer", "Treasury", "Keeper", *authority, *self.names())
        now(f"local chain {c.RPC} answering; making {len(keyed)} accounts' keys")
        for who in keyed:
            c.new_key(who)
            if who not in ("deployer", "Treasury"):
                self.keys[who] = c.keystore(who, pw)
        now(f"deploying the contracts ({DEPLOYMENT})")
        c.deploy_system(c.FULL)
        self.say(f"  local chain {c.RPC}; contracts deployed ({DEPLOYMENT})")
        now("announcing the file's [deployment] and mining to the round it counts from")
        counts_from = self.change_parameters(pw)

        starting = [o for o in s.orchestrators if o.enter_round == 1]
        now(None)  # set_up says its own count
        self.set_up(starting)
        now("seeding the market")
        self.bb = self.seed_market() if s.on_schedule else None
        setup_round = c.current_round()
        held = f"; {len(s.delegators)} delegator(s) bonded" if s.delegators else ""
        self.say(f"  in chain round {setup_round}: {', '.join(o.name for o in starting)} registered and bonded;"
                 f" {', '.join(a.name for a in s.apps)} funded{held}")

        now(f"starting {len(starting)} node(s) and their offers")
        for o in starting:
            self.start_orchestrator(o, node_bin, pw)
            self.offers[o.name] = {}
            for x in o.offers:
                self.start_offer(o.name, x.capability, x.price_micro_usdc, x.capacity)
        now("publishing the nodes' addresses on the Registry")
        setup_block = max((int(x["blockNumber"], 16) for x in self.publish(self.changes()).values()), default=None)
        now(f"starting {len(s.apps)} app signer(s) and the on-chain directory, until it lists every node and offer")
        for a in s.apps:  # no ports: no list of orchestrators
            c.start_signer(a.name, node_bin, self.keys[a.name], pw, c.PORT[f"signer-{a.name}"],
                           c.PORT[f"signer-{a.name}/metrics"], [])
        c.start("directory", [str(directory), "--rpc-url", c.RPC, "--listen", f"127.0.0.1:{c.PORT['sim-discovery']}",
                              "--controller", c.C["Controller"], "--service-registry", c.C["Registry"],
                              "--directory-interval", DIRECTORY_INTERVAL, "--refresh-interval", DIRECTORY_INTERVAL,
                              "--grants", "127.0.0.1"])
        self.discovery_url = f"http://127.0.0.1:{c.PORT['sim-discovery']}/discovery"
        listed_by = time.monotonic() + OFFERS_WAIT  # one deadline for the directory's addresses and offers
        wait("the directory to list every node whose address is published", self.directory_shows, OFFERS_WAIT,
             until=listed_by)
        self.chain_shows()
        wait("the directory to list every offer", lambda: self.listed() == self.offered(), OFFERS_WAIT, until=listed_by)
        self.say(f"  {', '.join(sorted(self.published))} published their addresses on the Registry by block"
                 f" {setup_block}; the on-chain directory at {upstream.PINS['onchain_discovery'][1][:12]} lists them")
        accounts = {n: c.ADDR[n] for n in self.names()}
        labels = c.RUN / "labels.json"
        labels.write_text(json.dumps({"scenario": s.name, "accounts": {addr: {"name": n, "simulated": True}
                                                                        for n, addr in accounts.items()}}))
        now("starting the explorer" if self.given is None
            else f"waiting for the explorer at {self.given[0]} to read this chain")
        self.start_explorer(labels)
        now("opening each app's Builder Core")
        self.loop.run_until_complete(self.open_engines())
        now("starting the inference gateways")
        self.start_gateways()
        now("waiting for every app to see every offer")
        self.seen()
        self.moved = False
        self.keeper = [str(c.RUN / "bin" / "lp2-keeper"), "--rpc-url", c.RPC, "--keystore-file", str(self.keys["Keeper"]),
                       "--keystore-password-file", str(pw), "--controller-address", c.C["Controller"],
                       "--claims-address", c.C["Claims"], "--poll", "1s"]
        c.start("keeper", self.keeper)
        # A bond counts from the round after the one it was made in: the file's
        # round 1 is the first in which every starting bond counts.
        first = setup_round + 1
        now(f"waiting for chain round {first}, the file's round 1")
        wait(f"chain round {first}", lambda: c.current_round() >= first, ROUND_WAIT)
        if c.current_round() != first:
            raise c.Failed(f"chain round {c.current_round()} began before the run could start in round {first}")
        self.chain_round = self.first = first
        self.scanned = c.block_number()
        self.round_start = int(c.logs(c.C["RoundClock"], "RoundStarted(uint256,uint256,bytes32)")[-1]["blockNumber"], 16)
        self.say(f"  explorer on {self.explorer}/, keeper running; the file's round 1 is chain round {first}")
        fault = [f"Test fault: {self.at_price[0]} advertises {self.at_price[1]} at exactly its price"] if self.at_price else []
        return {"first_chain_round": first, "accounts": accounts,
                "orchestrators": {o.name: {"face_micro_usdc": o.face_micro_usdc,
                                           "advertised_micro_usdc": {
                                               x.capability: self.advertising(o.name, x.capability, x.price_micro_usdc)
                                               for x in o.offers}}
                                  for o in s.orchestrators},
                "stand_ins": record.manifest_stand_ins(s, [x["stand_in"] for x in c.MANIFEST["stand_ins"]]) + list(STAND_INS) + record.stand_ins(s) + fault
                + (list(gateway_app.STAND_INS) if self.gateways else []),
                "changed_parameters": (record.changed_parameters(s, counts_from) if counts_from else [])
                + record.calendar_parameters(s, first),
                "node": c.MANIFEST["node"]["commit"]}

    def start_explorer(self, labels: Path) -> None:
        """The explorer the run reads: its own, started on the chain with
        these values as flags; or, given one, these values told to it through
        the status file, and a wait of at most EXPLORER_WAIT until its
        runs.json says it is reading this run. Until then whatever it shows
        may be another chain's, so a run it never takes up ends here."""
        network = {"rpc_url": c.RPC, "first_block": 0, "controller": c.C["Controller"],
                   "parameters": c.C["Parameters"], "stake_ledger": c.C["StakeLedger"], "claims": c.C["Claims"],
                   "usdc": c.C["MockUSDC"], "lpt": c.C["TestLPT"], "labels": str(labels)}
        if self.given is None:
            self.explorer = f"http://127.0.0.1:{c.PORT['explorer']}"
            c.start("explorer", [str(c.RUN / "bin" / "lp2-explorer"),
                                 *[x for key, flag in EXPLORER_FLAGS.items() for x in (flag, str(network[key]))],
                                 "--index-dir", str(c.RUN / "explorer-index"), "--listen",
                                 f"127.0.0.1:{c.PORT['explorer']}", "--requests-per-second", "500"])
            return
        url, run, tell = self.given
        self.explorer = url.rstrip("/")
        tell(network)
        self.say(f"  the network written for the explorer at {url}; waiting for it to read this chain")

        by = time.monotonic() + EXPLORER_WAIT  # no poll outlasts the wait

        def reads() -> bool:
            doc = get_json(f"{self.explorer}/runs.json", timeout=max(0.1, min(5.0, by - time.monotonic())))
            return isinstance(doc, dict) and doc.get("reading") == run
        try:
            wait(f"the explorer at {url} to read the chain", reads, EXPLORER_WAIT, until=by)
        except c.Failed:
            raise c.Failed(f"the explorer at {url} never read this run's chain: its runs.json did not say"
                           f" \"reading\": \"{run}\" within {EXPLORER_WAIT} s") from None
        self.say(f"  the explorer at {url} reads this chain")

    def explorer_json(self, path: str):
        """The explorer's JSON at `path`, or None. The run's own explorer is
        asked once, as get_json asks. A given explorer's error page is an
        answer, and None; one that gives no answer at all is asked again
        until EXPLORER_WAIT has passed, and then the run stops."""
        if self.given is None:
            return get_json(self.explorer + path)
        by = time.monotonic() + EXPLORER_WAIT  # no request outlasts the wait

        def answer():
            try:
                with urllib.request.urlopen(self.explorer + path,
                                            timeout=max(0.1, min(10.0, by - time.monotonic()))) as r:
                    return (r.read(),)
            except urllib.error.HTTPError:
                return (b"",)
            except (urllib.error.URLError, ConnectionError, OSError):
                return None
        try:
            body, = wait(f"an answer from the explorer at {self.explorer}", answer, EXPLORER_WAIT, every=2, until=by)
        except c.Failed:
            raise ExplorerStopped(f"the explorer at {self.explorer} stopped answering: no answer to {path} for"
                                  f" {EXPLORER_WAIT} s") from None
        try:
            return json.loads(body)
        except ValueError:
            return None

    def set_up(self, starting: list[scenario.Orchestrator]) -> None:
        """Every participant's starting money and stake, each account's own
        transactions in their order and different accounts' at once: the
        deployer's LPT to each node there from round 1 (`starting`) and each
        delegator and mock USDC to each app, for each starting node a budget
        (the first) or nothing and an earmark of the node's face; then each
        starting node registers and bonds its own stake; then each delegator
        bonds to the node it starts on, and each app funds its account at the
        Broker for each starting node in turn. A node that enters later does
        all of its own in its round (enter)."""
        s = self.s
        funds = [(a, o, a.budget_micro_usdc if i == 0 else 0, o.face_micro_usdc)
                 for a in s.apps for i, o in enumerate(starting)]
        lpt = [(x.name, x.self_stake_lpt * scenario.LPT_WEI) for x in starting if x.self_stake_lpt] + \
              [(d.name, d.lpt * scenario.LPT_WEI) for d in s.delegators]
        sends = ([(c.C["TestLPT"], "transfer(address,uint256)", (c.ADDR[n], wei)) for n, wei in lpt]
                 + [(c.C["MockUSDC"], "mint(address,uint256)", (c.ADDR[a.name], deposit + earmark))
                    for a, _, deposit, earmark in funds])

        def node(o: scenario.Orchestrator) -> None:
            c.send(c.KEY[o.name], c.C["Registry"], "register()")
            if o.self_stake_lpt:
                self.stake(o.name, "bond", c.ADDR[o.name], str(o.self_stake_lpt * scenario.LPT_WEI))
            count.add("registered")

        def delegator(d: scenario.Delegator) -> None:
            self.stake(d.name, "bond", c.ADDR[d.start_on], str(d.lpt * scenario.LPT_WEI))
            count.add("bonded")

        def app(a: scenario.App) -> None:
            for _, o, deposit, earmark in (f for f in funds if f[0] is a):
                fund(a.name, deposit, earmark, o.name)
                count.add("deposits")
            if c.call(c.C["MockUSDC"], "balanceOf(address)", c.ADDR[a.name]) != 0:
                raise c.Failed(f"{a.name}'s wallet is not empty after funding, so it cannot stand for what was released")
            count.add("apps")

        def said(done: dict) -> str:
            bonded = f"; {done.get('bonded', 0)} of {len(s.delegators)} delegators bonded" if s.delegators else ""
            return (f"  setup: {done.get('sent', 0):,} of {len(sends):,} transfers and mints sent,"
                    f" {done.get('mined', 0):,} mined; {done.get('registered', 0)} of {len(starting)} nodes registered"
                    f" and bonded; funded {done.get('apps', 0)} of {len(s.apps)} apps ({done.get('deposits', 0):,} of"
                    f" {len(funds):,} deposits at their nodes){bonded}")
        with Count(self.say, said) as count:
            send_in_order("deployer", sends, count)
            at_once(node, starting)
            at_once(lambda x: x[0](x[1]), [(delegator, d) for d in s.delegators] + [(app, a) for a in s.apps])

    def change_parameters(self, pw: Path) -> int | None:
        """[deployment]: the authority announces each changed group in this
        round, A, and the run starts rounds, as the keeper would, until A + 7,
        when they count (R-25). The chain round they count from, or None."""
        changes = scenario.announcements(self.s.deployment)
        if not changes:
            return None
        key = self.keys["G"]
        a = c.current_round()
        for group, values in changes:
            out = c.sh([str(c.RUN / "bin" / "lp2-params"), "--rpc-url", c.RPC, "--parameters-address", c.C["Parameters"],
                        "--round-clock-address", c.C["RoundClock"], "--keystore-file", str(key),
                        "--keystore-password-file", str(pw), "announce", group, *map(str, values)], check=False)
            if f"counts from round {a + NOTICE}" not in out:
                raise c.Failed(f"lp2-params announce {group}: {out[-300:]}")
        length = int(c.PARAMS["round_length_blocks"])
        while c.current_round() < a + NOTICE:
            left = c.round_started_at() + length - c.block_number()
            if left > 0:
                c.mine(left)
            c.send(c.KEY["Keeper"], c.C["RoundClock"], "initializeRound()")
        self.say(f"  in chain round {a}: announced {', '.join(f'{k} {v}' for k, v in self.s.deployment.items())};"
                 f" in force from chain round {a + NOTICE}, reached by mining")
        return a + NOTICE

    def names(self) -> list[str]:
        """Every participant of the file, in its order: nodes, apps, delegators."""
        s = self.s
        return ([o.name for o in s.orchestrators] + [a.name for a in s.apps] + [d.name for d in s.delegators]
                + [x.name for x in s.traders])

    def lp2_stake(self, who: str, *argv: str) -> tuple[str, str]:
        """lp2-stake as `who`: its output, a refusal included, and its errors."""
        return run_out([str(c.RUN / "bin" / "lp2-stake"), "--rpc-url", c.RPC, "--keystore-file", str(self.keys[who]),
                     "--keystore-password-file", str(c.RUN / "pw"), "--stake-ledger-address", c.C["StakeLedger"],
                     "--claims-address", c.C["Claims"], "--registry-address", c.C["Registry"],
                     "--lpt-address", c.C["TestLPT"], "--controller-address", c.C["Controller"], *argv])

    def stake(self, who: str, *argv: str) -> None:
        out, err = self.lp2_stake(who, *argv)
        if not out.splitlines() or not out.splitlines()[-1].startswith("sent:"):
            raise c.Failed(f"lp2-stake {argv[0]} as {who}: {(out + chr(10) + err)[-300:]}")
        c.receipt(out.splitlines()[-1].split("tx ")[-1].rstrip(")"))

    def advertising(self, node: str, capability: str, price: int) -> int:
        """What the node advertises for an offer: its price less one, or the price itself under the test fault."""
        return price if self.at_price == (node, capability) else price - 1

    def start_offer(self, node: str, capability: str, price: int, capacity: int) -> None:
        """An offer: the launcher's runner for it, registering with the node by
        heartbeat at the price less one and the capacity; for the tiny-model
        runner, the model server's registration (gateway_app.offer)."""
        if self.s.capabilities[capability] == scenario.GATEWAY_RUNNER:
            c.start(f"offer-{node}-{capability}", [
                sys.executable, str(upstream.HERE / "gateway_app.py"), "offer", self.url(node), str(self.secret),
                capability, usd(self.advertising(node, capability, price)), str(capacity),
                f"http://127.0.0.1:{c.PORT['model']}", c.MANIFEST["model"]["sha256"]])
            self.offers[node][capability] = (price, capacity)
            self.moved = True
            return
        c.start(f"offer-{node}-{capability}", [
            sys.executable, str(upstream.HERE / "hello.py"),
            str(self.runner_source / RUNNERS[self.s.capabilities[capability]][0]), str(c.PORT[f"offer-{node}-{capability}"]),
            str(self.s.hold_ms.get(capability, 0)), self.url(node), str(self.secret), capability,
            usd(self.advertising(node, capability, price)), str(capacity)])
        self.offers[node][capability] = (price, capacity)
        self.moved = True

    def stop_offer(self, node: str, capability: str) -> None:
        """A withdrawal: SIGINT to the offer's runner, which unregisters as it stops."""
        import signal
        p = c.PROCS.pop(f"offer-{node}-{capability}")
        p.send_signal(signal.SIGINT)
        try:
            p.wait(30)
        except Exception as error:  # noqa: BLE001 - a runner that does not stop is a failed act
            raise c.Failed(f"{node}'s runner for {capability} did not stop on SIGINT: {error!r}") from None
        if p.returncode != 0:
            raise c.Failed(f"{node}'s runner for {capability} exited {p.returncode} on SIGINT, not 0")
        del self.offers[node][capability]
        self.moved = True

    def offer_act(self, act: StakeAct) -> dict:
        """An offer or its withdrawal: refused NOT_OFFERED for a capability the
        node does not offer, ALREADY_OFFERED for one it does, PRICE_NOT_ON_FACE
        off its node's face; else its runner started or stopped."""
        mine, a = self.offers[act.who], act.args
        code = None
        if act.act == "withdraw-offer":
            if a["capability"] in mine:
                self.stop_offer(act.who, a["capability"])
            else:
                code = "NOT_OFFERED"
        elif a["capability"] in mine:
            code = "ALREADY_OFFERED"
        else:
            o = next(o for o in self.s.orchestrators if o.name == act.who)
            try:
                scenario.on_face(a["price_micro_usdc"], o.face_micro_usdc, o.name, a["capability"])
                self.start_offer(act.who, a["capability"], a["price_micro_usdc"], a["capacity"])
            except scenario.ScenarioError as refused:
                code = refused.code
        return {"outcome": "refused" if code else "succeeded", "code": code, "results": {}}

    def seen(self, until: float | None = None) -> None:
        """Wait until the directory lists exactly the offers in force,
        at their advertised prices, and every app's Builder Core has read
        them: both within OFFERS_WAIT, or by the deadline `until` of the
        step that asks."""
        until = time.monotonic() + OFFERS_WAIT if until is None else until
        want = self.offered()
        wait("the directory to list the offers in force", lambda: self.listed() == want, OFFERS_WAIT, every=0.25,
             until=until)
        urls = {self.url(o.name): o.name for o in self.s.orchestrators}

        def gateways_see() -> bool:
            """Each gateway's Builder Core sees exactly the offers in force of its app's capability."""
            for g in self.gateways.values():
                got = g.offers()
                if got is None or {(urls.get(u), cap, p) for u, cap, p in got} != {x for x in want if x[1] == g.capability}:
                    return False
            return True

        def read() -> bool:
            self.refresh_engines()
            return all({(urls.get(r.orchestrator_url), r.app, int(r.price_info.price) if r.price_info and r.price_info.price
                         is not None else None) for r in engine.discovery.snapshot.runners} == want
                       for engine, _, _ in self.engines.values()) and gateways_see()
        try:
            wait("every app's Builder Core to read the offers in force", read, OFFERS_WAIT, every=0.25, until=until)
        except c.Failed:
            raise c.Failed(f"an app's Builder Core did not see the offers in force, {sorted(want)}, within {OFFERS_WAIT} s")

    def in_round(self, what: str) -> None:
        """Stop the run unless the chain is still in the logical round's chain
        round: work of a round that ran into the next would be recorded, and
        its jobs booked, under the wrong chain round."""
        now = c.current_round()
        if now != self.chain_round:
            raise c.Failed(f"{what} ran into chain round {now}, past round {self.chain_round - self.first + 1}'s chain"
                           f" round {self.chain_round}: a longer round ({ROUND_WAIT} s at most) or less in one is needed")

    def enter(self, o: scenario.Orchestrator) -> list[tuple[StakeAct, dict]]:
        """A node entering in this round, before anyone sees it: it registers
        and bonds its own stake through lp2-stake, each app funds an earmark
        of one face toward it, its node starts, and its offers' runners
        register. Each act with what came of it. It publishes its address,
        and the run waits for every app to see it, in the round's next step
        (address)."""
        out = [(StakeAct(o.name, "register", {}), None)]
        out[0] = (out[0][0], self.stake_act(out[0][0]))
        wei = o.self_stake_lpt * scenario.LPT_WEI
        c.send(c.KEY["deployer"], c.C["TestLPT"], "transfer(address,uint256)", c.ADDR[o.name], wei)
        bond = StakeAct(o.name, "bond", {"node": o.name, "amount_wei": wei})
        out.append((bond, self.stake_act(bond)))
        for a in self.s.apps:
            c.fund(a.name, 0, o.face_micro_usdc, o.name)
        self.start_orchestrator(o, self.node_bin, self.pw)
        self.offers[o.name] = {}
        for x in o.offers:
            act = StakeAct(o.name, "offer", {"capability": x.capability, "price_micro_usdc": x.price_micro_usdc,
                                             "capacity": x.capacity})
            out.append((act, self.offer_act(act)))
        self.in_round(f"{o.name}'s entry")
        self.say(f"    {o.name} registered in chain round {c.current_round()}: isRegistered"
                 f" {c.call(c.C['Registry'], 'isRegistered(address)', c.ADDR[o.name])}, its offers up {sorted(self.offers[o.name])}")
        return out

    def start_orchestrator(self, o: scenario.Orchestrator, node_bin: Path, pw: Path) -> None:
        """The unmodified orchestrator for node o, at o's face, with no runner
        file: its runners register by heartbeat with the bootstrap secret."""
        price, chain = c.MANIFEST["price"], c.MANIFEST["chain"]
        d = c.RUN / f"orchestrator-{o.name}"
        d.mkdir(exist_ok=True)
        port, metrics = c.PORT[f"orch-{o.name}"], c.PORT[f"orch-{o.name}/metrics"]
        c.start(f"orchestrator-{o.name}", [
            str(node_bin / "livepeer-orchestrator"), "--config=", "--network", "lp2-demo", "--data-dir", str(d),
            "--listen", f"127.0.0.1:{port}", "--metrics-listen", f"127.0.0.1:{metrics}",
            "--bootstrap-secret-file", str(self.secret), "--runner-grants", "127.0.0.1",
            "--health-grants", "127.0.0.1", "--keystore-file", str(self.keys[o.name]),
            "--keystore-password-file", str(pw), "--rpc-url-file", str(c.RPC_FILE),
            "--chain-id", str(chain["chain_id"]), "--controller-address", c.C["Controller"],
            "--redeemer-db", str(d / "payments.sqlite"), "--wei-per-usd", price["wei_per_usd"],
            "--ticket-face-value", str(o.face_micro_usdc), "--ticket-win-prob", price["ticket_win_prob"]], cwd=d)
        c.wait_up(f"orchestrator-{o.name}", metrics)

    # --- each node's address on the Registry --------------------------------

    def changes(self) -> list[tuple[str, str]]:
        """Each node whose address its offers now change (world.addressing)."""
        return addressing(set(self.published), self.offers, [o.name for o in self.s.orchestrators])

    def publish(self, changes: list[tuple[str, str]]) -> dict[str, dict]:
        """Each change sent at once, from each node's own key (its operator
        key, R-26): setServiceURI(node, its URL) to publish, the empty string
        to clear, each asked first and sent with a fifth over its estimate,
        as lp2-stake sends. Each receipt, by node; a refused one stops the run."""
        def one(change: tuple[str, str]) -> tuple[str, dict]:
            n, act = change
            uri = self.url(n) if act == "publish" else ""
            args = (c.ADDR[n], uri)
            call = {"from": c.ADDR[n], "to": c.C["Registry"], "data": c.sh(["cast", "calldata", SERVICE_URI, *args])}
            asked = c.rpc_batch([("eth_estimateGas", [call])])[0]
            if "error" in asked:
                raise c.Failed(f"{n}'s {act} of its address on the Registry was refused: {asked['error']}")
            gas = int(asked["result"], 16)
            got = self.send_own(n, SERVICE_URI, args, gas + gas // 5, to="Registry")
            if got["status"] != "0x1":
                raise c.Failed(f"{n}'s {act} of its address on the Registry reverted when mined:"
                               f" {reverted_with(got['transactionHash'])}")
            return n, got
        with ThreadPoolExecutor(max(1, min(ACTING, len(changes)))) as pool:
            done = dict(pool.map(one, changes))
        for n, act in changes:
            if act == "publish":
                self.published[n] = self.url(n)
            else:
                del self.published[n]
        return done

    def directory_shows(self) -> bool:
        """The directory lists, as the nodes it queries, exactly the published
        addresses, a node a fault has stopped aside (it keeps its address, and
        the directory drops what it cannot reach)."""
        doc = get_json(self.discovery_url, timeout=DIRECTORY_READ)
        if not isinstance(doc, list):
            return False
        got = {x.get("url") for e in doc if isinstance(e, dict) for x in e.get("nodes") or []}
        down = {self.url(n) for n in self.stopped()}
        return got - down == set(self.published.values()) - down

    def chain_shows(self) -> None:
        """The Registry's listing, walked as the directory walks it, holds
        exactly the published addresses, each under the node that published
        it: the URL an app is sent to is tied to the node it pays, and a
        ticket's recipient is reconciled against that node."""
        reg, got = c.C["Registry"], {}
        at = f"0x{c.call(reg, 'getFirstTranscoderInPool()'):040x}"
        for _ in range(c.call(reg, "getTranscoderPoolSize()")):
            raw = c.rpc("eth_call", [{"to": reg, "data": c.calldata("getServiceURI(address)", at)}, "latest"])[2:]
            length = int(raw[64:128], 16)
            got[c.name(at)] = bytes.fromhex(raw[128:128 + 2 * length]).decode()
            at = f"0x{c.call(reg, 'getNextTranscoderInPool(address)', at):040x}"
        if got != self.published:
            raise c.Failed(f"the Registry's listing is {got}, not the addresses published, {self.published}")

    def address(self, r: int) -> list[dict]:
        """The step's publications and clears (world.addressing), sent
        together; then one deadline, OFFERS_WAIT from the step's start, by which the
        directory lists exactly the published nodes and the directory and
        every app's Builder Core show the offers in force, each observation
        named when it is the one missing. Once they have, one walk of the
        Registry's listing checks that it is the published nodes; it is a
        check of what was seen, not a wait, and is outside the deadline.
        Each change as its line of the record, with the block of its receipt
        and the file round it was seen in."""
        changes = self.changes()
        if not changes and not self.moved:
            return []
        began = time.monotonic()
        until = began + OFFERS_WAIT
        sent = self.publish(changes)
        if changes:
            wait("the directory to show the round's publications and clears", self.directory_shows, OFFERS_WAIT,
                 every=0.25, until=until)
        self.seen(until)
        if changes:
            self.chain_shows()
        self.moved = False
        self.in_round("the round's publications, clears and offers")
        seen = c.current_round() - self.first + 1
        if changes:
            self.say("    " + "; ".join(f"{n} {'published ' + self.url(n) if act == 'publish' else 'cleared its address'}"
                                        f" (block {int(sent[n]['blockNumber'], 16)})" for n, act in changes)
                     + f"; shown by the directory and every app's Builder Core in {time.monotonic() - began:.1f} s")
        else:
            self.say(f"    the changed offers were listed and seen by every app's Builder Core in"
                     f" {time.monotonic() - began:.1f} s")
        return [record.address_line(r, n, act, self.url(n) if act == "publish" else None,
                                    int(sent[n]["blockNumber"], 16), seen) for n, act in changes]

    def stopped(self) -> set:
        """Each node a fault has stopped and not yet started again."""
        return {self.s.faults[i].node for i, seen in self.down.items()
                if self.s.faults[i].service == scenario.NODE_SERVICE and seen.get("started_chain_round") is None}

    def offered(self) -> set:
        """Each (node, capability, advertised price) in force that discovery
        can list: a node a fault has stopped and not yet started again is left
        out, its offers standing. It reads the stops and starts that have run,
        not the file's schedule, so a wait before the round's faults (a later
        node's entry) expects what discovery lists then."""
        stopped = self.stopped()
        return {x for n in self.offers if n not in stopped for x in self.offered_by(n)}

    def offered_by(self, node: str) -> set:
        """Each (node, capability, advertised price) of one node's offers in force, down or not."""
        return {(node, cap, self.advertising(node, cap, price)) for cap, (price, _) in self.offers.get(node, {}).items()}

    def listed(self) -> set:
        """Each (node, capability, advertised price) the directory lists now."""
        return {(n, cap, price - 1) for n, mine in self.listing().items() for cap, (price, _) in mine.items()}

    def listing(self) -> dict[str, dict[str, tuple[int, int]]]:
        """Each node's runners as the directory lists them now, by
        capability: (price, capacity), the price being the advertised one
        and one (convention 2)."""
        doc = get_json(self.discovery_url, timeout=DIRECTORY_READ) or []
        by_url = {self.url(o.name): o.name for o in self.s.orchestrators}
        out: dict[str, dict[str, tuple[int, int]]] = {}
        for e in doc:
            node = by_url.get(e.get("address"))
            for runner in e.get("runners") or []:
                price = (runner.get("price_info") or {}).get("price")
                if node and price is not None:
                    out.setdefault(node, {})[runner["app"]] = (int(price) + 1, runner.get("capacity") or 0)
        return out

    async def open_engines(self) -> None:
        from livepeer_builder import ActorContext, BuilderEngine, EngineSettings
        from livepeer_builder.runtime.assembly import EngineSupply
        # One at a time: two engines created at once in one process failed on their schema.
        for a in self.s.apps:
            if a.via == scenario.GATEWAY:
                continue
            policy = OnlyNode()
            settings = EngineSettings(
                database_url=f"sqlite+aiosqlite:///{c.RUN / f'builder-{a.name}.db'}",
                discovery_url=self.discovery_url, signer_url=f"http://127.0.0.1:{c.PORT[f'signer-{a.name}']}",
                max_paid_attempts=1, allocation_mode="per_application", shared_payment_key=f"local-{a.name}",
                shared_allocation_id=None, cost_sync_interval_s=3600, discovery_interval_s=ENGINE_READS_S)
            engine = await self.stack.enter_async_context(
                await BuilderEngine.create(settings, supply=EngineSupply(selection=policy, usage_source=None)))
            actor = ActorContext(actor_id=a.name, permissions=frozenset({"discover", "jobs.run", "jobs.read", "costs.read"}))
            self.engines[a.name] = (engine, actor, policy)

    def start_gateways(self) -> None:
        """Each gateway app's gateway, with its own signer, the run's discovery
        service and the closed port as Batteries' address, until it is ready."""
        for a in self.s.gateway_apps:
            g = gateway_app.GatewayApp(a.name, a.calls, c.PORT[f"gateway-{a.name}"], self.gateway_python, c.RUN)
            env = g.environment(f"http://127.0.0.1:{c.PORT[f'signer-{a.name}']}", self.discovery_url,
                                c.PORT[CLOSED_PORT])
            began = time.monotonic()
            try:
                g.start(c.PROCS, env)
            except RuntimeError as error:
                raise c.Failed(str(error)) from None
            self.gateways[a.name] = g
            self.say(f"  {a.name}'s inference gateway ready on port {g.port} in {time.monotonic() - began:.1f} s")

    def step(self, act: Job) -> dict:
        """One step of a gateway app's task through its gateway, held to the
        node the task's route named, after a short wait for its Builder Core
        to show a free slot there (gateway_app.wait_for_slot). It books as an embedded app's job does (outcome_of), from the
        Builder Core job the gateway ran for this call; a call the gateway ran
        no job for books 0, `gateway_refused`. The run stops when Builder Core
        ran it at another node, or when its payment left other than exactly
        the one ticket its booking says (gateway_app.new_ticket): a booked
        call's ticket, at the named node and of its price, is what joins it
        to its FeeSettled."""
        import types
        g, url = self.gateways[act.who], self.url(act.to)
        try:
            waited = g.wait_for_slot(url)
            before = self.payer_tickets(act.who)
            began = time.monotonic()
            status, job = g.call(act.step, url, ROUND_WAIT)
        except RuntimeError as error:
            raise c.Failed(str(error)) from None
        if job is None:
            done = {"outcome": "refused", "code": "gateway_refused", "booked_micro_usdc": 0,
                    "evidence": f"the gateway answered {status} and ran no job"}
        else:
            ran = {a["orchestrator_url"] for a in job["attempts"] if a["orchestrator_url"]}
            if ran - {url}:
                raise c.Failed(f"{act.who}'s step {act.step} was held to {act.to} ({url}) and the gateway's Builder"
                               f" Core ran it at {sorted(ran)}")

            def ns(value):
                if isinstance(value, dict):
                    return types.SimpleNamespace(**{k: ns(v) for k, v in value.items()})
                return [ns(v) for v in value] if isinstance(value, list) else value
            done = outcome_of(ns(job), act.price_micro_usdc)
            if status != 200 and done["outcome"] == "succeeded":
                done = {**done, "outcome": "refused", "code": "gateway_failed",
                        "evidence": f"the gateway answered {status} to a job Builder Core ran"}
        try:
            sig = self.ticket_of(act, before, done["booked_micro_usdc"])
            if sig is not None:
                manifest, allocation = gateway_app.paid_session(job)
                g.paid.append({"manifest": manifest, "allocation": allocation, "node": act.to, "payer": act.who,
                               "sig": sig, "price": act.price_micro_usdc, "request": job["operation_ref"]})
        except gateway_app.Unattributable as error:
            raise c.Failed(f"{act.who}'s step {act.step} to {act.to}: {error}") from None
        self.say(f"    {act.who} step {act.step} to {act.to}: HTTP {status} in {time.monotonic() - began:.1f} s"
                 f" (a slot free after {waited:.1f} s), run at {act.to}, {done['outcome']}"
                 + (f" {done['code']}: {done['evidence']}" if done["code"] else "")
                 + (f"; its ticket {sig[:12]}... at {act.to}" if sig else ""))
        return done

    def payer_tickets(self, payer: str) -> dict[str, dict[str, int]]:
        """The payer's winning tickets each running node holds now, from its
        redeemer database, read-only: {node: {signature: face}}."""
        import sqlite3
        out = {}
        for node in self.offers:
            db = c.RUN / f"orchestrator-{node}" / "payments.sqlite"
            if not db.is_file():
                continue
            with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)) as con:
                rows = con.execute("SELECT sig, face_value FROM winning_tickets WHERE lower(payer_address) = ?",
                                   (c.ADDR[payer].lower(),)).fetchall()
            out[node] = {bytes(sig).hex(): int.from_bytes(face, "big") if isinstance(face, bytes) else int(face)
                         for sig, face in rows}
        return out

    def ticket_of(self, act: Job, before: dict, booked: int) -> str | None:
        """The one ticket a call's payment left (gateway_app.new_ticket), once
        the node has stored it; a moment more is waited, so a second is seen."""
        expected = 1 if booked else 0
        end = time.monotonic() + gateway_app.TICKET_WAIT
        while True:
            after = self.payer_tickets(act.who)
            new = sum(1 for n, mine in after.items() for sig in mine if sig not in before.get(n, {}))
            if new >= expected or time.monotonic() > end:
                break
            time.sleep(0.1)
        time.sleep(0.5)
        return gateway_app.new_ticket(before, self.payer_tickets(act.who), act.to, act.price_micro_usdc, booked)

    def joined_settlements(self) -> list[dict]:
        """Every FeeSettled, as gateway_app.usage_rows reads them: with its ticket's signature."""
        return [{"id": f"{x['tx']}:{x['hash']}", "sig": x["sig"], "node": c.name(x["node"]), "payer": c.name(x["payer"]),
                 "gross": x["gross"]} for x in c.settlements()]

    def give_usage(self) -> None:
        """Each gateway's settled calls so far, joined by ticket, handed to its usage source."""
        if not self.gateways:
            return
        settlements = self.joined_settlements()
        for g in self.gateways.values():
            try:
                g.give_usage(settlements)
            except (RuntimeError, gateway_app.Unattributable) as error:
                raise c.Failed(str(error)) from None

    # --- the world --------------------------------------------------------------

    def settled(self, chain_round: int) -> tuple[dict, dict, dict]:
        """The chain round's FeeSettled: fees by node, settled by payer and
        node, and each node's tickets as {gross: count}."""
        fees, settled, tickets = {}, {}, {}
        for x in c.settlements():
            if x["round"] != chain_round:
                continue
            node, payer = c.name(x["node"]), c.name(x["payer"])
            fees[node] = fees.get(node, 0) + x["gross"]
            mine = settled.setdefault(payer, {})
            mine[node] = mine.get(node, 0) + x["gross"]
            counts = tickets.setdefault(node, {})
            counts[x["gross"]] = counts.get(x["gross"], 0) + 1
        return fees, settled, tickets

    def stakes(self, chain_round: int) -> dict[str, int]:
        nodes = [o.name for o in self.s.orchestrators]
        got = c.calls([(c.C["StakeLedger"], "stakeAt(address,uint256)", (c.ADDR[n], chain_round)) for n in nodes])
        return dict(zip(nodes, got))

    def view(self, name: str) -> View:
        """What `name` sees: the round's public view, read once a round, and its own `me`."""
        if self.public is None or self.public[0] != self.chain_round:
            self.public = (self.chain_round, self.read_public())
        nodes = self.public[1]
        if name in self.engines or any(a.name == name for a in self.s.gateway_apps):
            me = {"deposit_micro_usdc": c.call(c.C["Broker"], "getSenderInfo(address)", c.ADDR[name])}
        elif name in self.votes:
            me = {"member": name in self.members(self.chain_round), "votes": dict(self.votes[name])}
        elif any(d.name == name for d in self.s.delegators):
            me = self.holder(name, nodes)
        else:
            me = {}
        return View(self.chain_round - self.first + 1, nodes, me)

    def holder(self, name: str, nodes: dict[str, NodeView]) -> dict:
        """A delegator's own: its bond staying at each node, and each node's
        claimed rounds whose part it may withdraw.

        A claimed round's part is fixed by its claim (the round's bond and
        pot), and once withdrawn it stays so: a part read as 0, or as
        withdrawn, is not asked again. Only a part still due is, so a
        holder's reads do not grow with every round claimed."""
        ledger, claims, me = c.C["StakeLedger"], c.C["Claims"], c.ADDR[name]
        staying = c.calls([(ledger, "stayingOf(address,address)", (me, c.ADDR[n])) for n in nodes])
        claimed = [(n, r) for n, v in nodes.items() for r in v.claimed_rounds]
        asked = [(n, r) for n, r in claimed if (name, n, r) not in self.parts_final]
        for (n, r), (amount, withdrawn) in zip(asked, answers(
                [(claims, "partOf(address,address,uint256)", (me, c.ADDR[n], r)) for n, r in asked])):
            if not amount or withdrawn:
                self.parts_final[(name, n, r)] = (amount, withdrawn)
        due: dict[str, list[int]] = {}
        for n, r in asked:
            if (name, n, r) not in self.parts_final:
                due.setdefault(n, []).append(r)
        return {"bonds_wei": {n: b for n, b in zip(nodes, staying) if b}, "parts_due": due}

    def read_public(self) -> dict[str, NodeView]:
        """Every node as anyone could see it at the round's start: its offers,
        last round's fees, its stake now and once every move has counted,
        and the rounds it may claim and has claimed."""
        r = self.chain_round
        offers = {n: {cap: OfferView(p, k) for cap, (p, k) in mine.items()} for n, mine in self.listing().items()}
        by_round: dict[int, dict[str, int]] = {}
        for x in c.settlements():
            fees_of = by_round.setdefault(x["round"], {})
            fees_of[c.name(x["node"])] = fees_of.get(c.name(x["node"]), 0) + x["gross"]
        stake = self.stakes(r)
        due = self.stakes(r + MOST_ROUNDS + 1)
        earned = list(range(self.first, r))
        for n in earned:
            if n not in self.delays:
                self.delays[n] = c.words(c.C["Parameters"], "valuesAt(uint256,uint256)", 4, n)[2]
        entered = r - self.first + 1
        names = [o.name for o in self.s.orchestrators if o.enter_round <= entered]
        pairs = [(o, n) for o in names for n in earned]
        staked = c.calls([(c.C["StakeLedger"], "stakeAt(address,uint256)", (c.ADDR[o], n)) for o, n in pairs])
        claimed = c.calls([(c.C["Claims"], "entitlementOf(address,uint256)", (c.ADDR[o], n)) for o, n in pairs])
        cuts = c.calls([(c.C["StakeLedger"], "cutAt(address,uint256)", (c.ADDR[o], r + 1)) for o in names])
        shares = answers([(c.C["Broker"], "feeShareOf(address)", (c.ADDR[o],)) for o in names])
        nodes = {}
        for o, cut, (kept, after, after_from) in zip(names, cuts, shares):
            mine = [(n, st, cl) for (who, n), st, cl in zip(pairs, staked, claimed) if who == o]
            claimable = tuple(n for n, st, cl in mine if not cl and st and by_round.get(n, {}).get(o)
                              and n + self.delays[n] <= r <= n + self.delays[n] + record.CLAIM_WINDOW)
            nodes[o] = NodeView(offers.get(o, {}), by_round.get(r - 1, {}).get(o, 0), stake[o], due[o],
                                tuple(by_round.get(n, {}).get(o, 0) for n in earned), claimable,
                                tuple(n for n, _, cl in mine if cl), cut, after if after_from else kept,
                                jobs_sent_by_round=self.tally.of(o)[0], jobs_failed_by_round=self.tally.of(o)[1])
        return nodes

    def members(self, chain_round: int, block="latest") -> list[str]:
        """Scores' members of the chain round, by name, in byte order."""
        words = c.words(c.C["Scores"], "membersAt(uint256)", chain_round, block=block)
        by = {c.ADDR[o.name].lower(): o.name for o in self.s.orchestrators}
        return sorted((by[f"0x{w:040x}"] for w in words[2:2 + words[1]]), key=str.encode)

    def apply(self, act: Job) -> dict:
        """What came of one job: its outcome, Builder Core's failure kind when
        it did not succeed, and what it booked."""
        if act.to is None:
            return {"outcome": "refused", "code": "no_offering", "booked_micro_usdc": 0}
        self.in_round(f"{act.who}'s {act.capability} job")
        self.node_jobs[act.to] = self.node_jobs.get(act.to, 0) + 1
        fail = fails(self.s, act.to, self.chain_round - self.first + 1, self.node_jobs[act.to])
        done = self.step(act) if act.who in self.gateways else self.loop.run_until_complete(self.job(act, fail))
        self.tally.job(act.to, done)
        return done

    def stake_act(self, act: StakeAct) -> dict:
        """One act on stake by lp2-stake, as `act.who`: succeeded, or refused
        with the contract's code; a claim's mint and a withdrawal's LPT read
        from its transaction's events."""
        if act.act in VALIDATOR_ACTS:
            return self.validator_act(act)
        if act.act in OFFER_ACTS:
            return self.offer_act(act)
        argv = [act.act]
        for key in ACTS[act.act]:
            value = act.args[key]
            argv.append(c.ADDR[value] if key in ("node", "from", "to") else
                        ",".join(map(str, value)) if isinstance(value, list) else str(value))
        out, err = self.lp2_stake(act.who, *argv)
        # Its last line of output says what came of the act; an error is on its own stream.
        last = (out.splitlines() or [""])[-1] if not err.splitlines() or "lp2-stake" not in err.splitlines()[-1] \
            else err.splitlines()[-1]
        if last.startswith("refused: "):
            return {"outcome": "refused", "code": last.split()[1], "results": {}}
        if " reverted" in last:
            # Asked first and accepted, then refused once mined: the code the
            # contract reverted with, read from its trace.
            tx = next(w for w in last.split() if w.startswith("0x") and len(w) == 66)
            outcome, code, detail = reverted_with(tx)
            if outcome == "out_of_gas":
                return {"outcome": "out_of_gas", "code": None, "results": {}, "detail": detail}
            self.say(f"    {act.who}'s {act.act} was accepted when asked and refused when mined: {code} ({detail})")
            return {"outcome": "refused", "code": code, "results": {}}
        if not last.startswith("sent:"):
            raise c.Failed(f"lp2-stake {act.act} as {act.who}: {(out + chr(10) + err)[-300:]}")
        got = c.receipt(last.split("tx ")[-1].rstrip(")"))
        results = {}
        if act.act == "claim":
            claimed = [lg["data"][2:] for lg in got["logs"] if lg["topics"][0] == c.topic(CLAIMED)]
            results["minted_wei"] = sum(int(d[64 * 2:64 * 3], 16) for d in claimed)
            results["score"] = int(claimed[0][64:128], 16)  # Claimed: (payout, score, paid, cut, pot)
        elif act.act == "withdraw-parts":
            results["received_wei"] = sum(int(lg["data"][2 + 64:2 + 128], 16) for lg in got["logs"]
                                          if lg["topics"][0] == c.topic(PARTS_WITHDRAWN))
        elif act.act in ("set-cut", "set-fee-share"):
            self.read_back(act, got)
        return {"outcome": "succeeded", "code": None, "results": results}

    def read_back(self, act: StakeAct, got: dict) -> None:
        """A reward cut or fee share set, read back from the contracts: the
        event's value and the round it counts from, and the contract's own
        figure for that round, each the act's; else the run stops."""
        node, cut = act.args["node"], act.act == "set-cut"
        value = act.args["cut_millionths" if cut else "kept_millionths"]
        event = c.topic(REWARD_CUT_SET if cut else FEE_SHARE_SET)
        logs = [lg for lg in got["logs"] if lg["topics"][0] == event]
        if len(logs) != 1:
            raise c.Failed(f"{node}'s {act.act} left {len(logs)} {'RewardCutSet' if cut else 'FeeShareSet'} events, not one")
        said, start = int(logs[0]["data"][2:66], 16), int(logs[0]["data"][66:130], 16)
        if cut:
            read = c.call(c.C["StakeLedger"], "cutAt(address,uint256)", c.ADDR[node], start)
        else:
            kept, after, after_from = answers([(c.C["Broker"], "feeShareOf(address)", (c.ADDR[node],))])[0]
            read = after if after_from == start else None
        if start != self.chain_round + 1:
            raise c.Failed(f"{node}'s {act.act} to {value} counts from chain round {start}, not {self.chain_round + 1}:"
                           f" it was not mined in round {self.chain_round - self.first + 1}'s chain round {self.chain_round}")
        if said != value or read != value:
            raise c.Failed(f"{node}'s {act.act} to {value}: the event says {said} from chain round {start}, the contract"
                           f" reads {read}")
        self.say(f"    read back: {node}'s {'reward cut' if cut else 'fee share'} is {read:,} from chain round {start}"
                 f" ({'StakeLedger.cutAt' if cut else 'TicketBroker.feeShareOf'}), as set")

    def validator_act(self, act: StakeAct) -> dict:
        """An opt-in or a vote, sent to Scores as the validator's own key, as
        the demo sends them: asked first, and refused with the contract's own
        code when it would revert; else sent with a fifth over its estimate,
        as lp2-stake sends, and refused with the code it reverted with when
        mined, if it did."""
        a = act.args
        args = (c.ADDR[a["node"]],) if act.act == "opt-in" else (c.ADDR[a["node"]], c.ADDR[a["target"]], a["score"])
        call = {"from": c.ADDR[act.who], "to": c.C["Scores"], "data": c.calldata(SCORES[act.act], *args)}
        asked = c.rpc_batch([("eth_estimateGas", [call])])[0]
        if "error" in asked:
            data = asked["error"].get("data") or "0x"
            data = data if isinstance(data, str) else data.get("data", "0x")
            return {"outcome": "refused", "code": errors().get(data[:10], data), "results": {}}
        gas = int(asked["result"], 16)
        got = self.send_own(act.who, SCORES[act.act], args, gas + gas // 5)
        if got["status"] != "0x1":
            outcome, code, detail = reverted_with(got["transactionHash"])
            if outcome == "out_of_gas":
                return {"outcome": "out_of_gas", "code": None, "results": {}, "detail": detail}
            self.say(f"    {act.who}'s {act.act} was accepted when asked and refused when mined: {code} ({detail})")
            return {"outcome": "refused", "code": code, "results": {}}
        if act.act == "vote":
            self.votes[act.who][a["target"]] = a["score"]
        return {"outcome": "succeeded", "code": None, "results": {}}

    def send_own(self, who: str, signature: str, args: tuple, gas: int, to: str = "Scores") -> dict:
        """Send to a contract (Scores unless named) as `who`'s own key, which
        its node also signs its redemptions with: an answer that is not a
        receipt (a nonce the node's own transaction took) is sent again, up
        to SEND_TRIES times, and one that names its transaction is waited for."""
        for _ in range(SEND_TRIES):
            got = c.send(c.KEY[who], c.C[to], signature, *args, gas=gas)
            if "status" in got:
                return got
            if got.get("transactionHash"):
                return c.receipt(got["transactionHash"])
            self.say(f"    {who}'s {signature} answered with no receipt, sent again: {json.dumps(got)[:200]}")
            time.sleep(1)
        raise c.Failed(f"{who}'s {signature} was not sent after {SEND_TRIES} tries: {json.dumps(got)[:300]}")

    def apply_all(self, acts: dict[str, list]) -> dict[str, list[dict]]:
        """Each participant's acts on stake, in its order, the participants at
        once: their keys are their own. What came of each, by participant.

        lp2-stake sends with a fifth over its gas estimate, which covers a
        first write that a transaction mined ahead of it adds. An act whose
        receipt failed and whose trace shows a call out of gas, with no
        revert data (world.mined_outcome), stops the run, naming it. Any
        other revert is a refusal, recorded with its code."""
        def one(who):
            return who, [self.stake_act(a) for a in acts[who]]
        with ThreadPoolExecutor(ACTING) as pool:
            done = dict(pool.map(one, [w for w in acts if acts[w]]))
        for who, came in done.items():
            for i, got in enumerate(came):
                if got["outcome"] == "out_of_gas":
                    raise c.Failed(f"{who}'s {acts[who][i].act} ran out of gas: {got['detail']}")
        # Every act was mined before this look: all in the round. The changed
        # offers, and any address they change, are waited for in the round's
        # next step (address).
        self.in_round("the round's acts on stake and offers")
        return done

    async def job(self, act: Job, fail: bool = False) -> dict:
        from livepeer_builder import JobRequest
        from livepeer_builder.errors import JobFailed
        engine, actor, _ = self.engines[act.who]
        request = JobRequest(app=act.capability, path=RUNNERS[self.s.capabilities[act.capability]][1],
                             payload={"name": act.who, **({"fail": True} if fail else {})})
        try:
            job = (await on_node(self.url(act.to), lambda: engine.jobs.run(actor, request))).job
        except JobFailed as failed:
            job = failed.job
        return outcome_of(job, act.price_micro_usdc)

    def apply_at_once(self, acts: list[Job]) -> list[dict]:
        """Jobs sent together: each as `apply` does it, all at once. Which of
        them a full node refuses is the race's."""
        failing = {}
        for i, a in enumerate(acts):
            if a.to is not None:
                self.node_jobs[a.to] = self.node_jobs.get(a.to, 0) + 1
                failing[i] = fails(self.s, a.to, self.chain_round - self.first + 1, self.node_jobs[a.to])

        async def all_of():
            return await asyncio.gather(*[self.job(a, failing[i]) for i, a in enumerate(acts) if a.to is not None])
        self.in_round(f"{len(acts)} job(s) at once")
        began = time.monotonic()
        got = iter(self.loop.run_until_complete(all_of()))
        out = [next(got) if a.to is not None else self.apply(a) for a in acts]
        for a, o in zip(acts, out):
            if a.to is not None:
                self.tally.job(a.to, o)
        counts = {}
        for o in out:
            counts[o["code"] or "succeeded"] = counts.get(o["code"] or "succeeded", 0) + 1
        self.say(f"    {len(acts)} job(s) at once in {time.monotonic() - began:.1f} s: "
                 + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        for seen in sorted({o["evidence"] for o in out if o.get("evidence")}):
            self.say(f"      refused as reported by Builder Core: {seen}")
        return out

    def end_round(self) -> RoundRead:
        """Wait for the chain round to end, then read it: the chain's
        settlements and stakes. The explorer's figures for it are looked for
        while the next round's end is waited for (look_explorer, explored)."""
        r = self.chain_round
        self.wait_round_end(r)
        ended = int(c.logs(c.C["RoundClock"], "RoundStarted(uint256,uint256,bytes32)")[-1]["blockNumber"], 16)
        for seen in self.down.values():
            if seen.get("service") == scenario.KEEPER_SERVICE and seen["stopped_chain_round"] == r:
                seen["length_blocks"] = ended - self.round_start
                self.say(f"    the keeper's round, chain round {r}, lasted {seen['length_blocks']} blocks")
        fees, settled, tickets = self.settled(r)
        self.give_usage()
        stake = self.stakes(r)
        minted: dict[str, int] = {}
        for lg in c.logs(c.C["Claims"], CLAIMED, ended):
            if self.round_start <= int(lg["blockNumber"], 16) < ended:
                node = c.name("0x" + lg["topics"][1][-40:])
                minted[node] = minted.get(node, 0) + int(lg["data"][2 + 64 * 2:2 + 64 * 3], 16)
        self.ended_block = self.round_start = ended
        self.chain_round = r + 1
        market, self.market_read = self.market_read, None
        self.tally.end_round()
        self.node_jobs = {}
        read = RoundRead(r, fees, stake, settled, None, minted, tickets, market,
                         offers=self.offers_at_end(r))
        self.explorer_due += ((r, ended),)
        if self.validating:
            read = self.validated(read, ended)
        return read

    def look_explorer(self) -> None:
        """One look, never a wait, for the explorer's figures of each ended
        round not yet read, oldest first, for explored() to give the record.
        The explorer publishes every 15 seconds, and a round's end does not
        wait for it: each look of a round's end also restarts the keeper
        (wait_round_end)."""
        while self.explorer_due:
            r, ended = self.explorer_due[0]
            doc = self.explorer_doc(r, ended)
            if doc is None:
                return
            self.explorer_due = self.explorer_due[1:]
            self.explorer_reads.append((r, self.explorer_figures(doc)))

    def explored(self, last: bool = False) -> list[tuple[int, dict]]:
        """Each ended round's explorer figures read since the last call, by
        chain round; with `last`, once the rounds are over, every one still
        unread, waited for."""
        if last:
            self.explorer_reads += [(r, self.explorer_round(r, ended)) for r, ended in self.explorer_due]
            self.explorer_due = ()
        out, self.explorer_reads = self.explorer_reads, []
        return out

    def voted(self) -> list[dict]:
        """Every vote Scores took over the run, from its Voted events and
        nothing the run logged: run.json's voted."""
        out = []
        for lg in c.logs(c.C["Scores"], VOTED):
            score, round_ = (int(lg["data"][2 + i:66 + i], 16) for i in (0, 64))
            out.append({"chain_round": round_, "node": c.name("0x" + lg["topics"][1][-40:]),
                        "target": c.name("0x" + lg["topics"][2][-40:]), "score": score})
        return out

    def validated(self, read: RoundRead, ended: int) -> RoundRead:
        """The round's scores, read at its last block, its members, and R-10's
        two amounts with each member's pay, from the mint the keeper sends
        once the next round has started (RoundSharesMinted, ValidatorPaid)."""
        import dataclasses
        r, nodes = read.chain_round, [o.name for o in self.s.orchestrators]
        scores = dict(zip(nodes, c.calls([(c.C["Scores"], "scoreOf(address)", (c.ADDR[n],)) for n in nodes], ended - 1)))
        members = self.members(r, ended - 1)
        round_topic = f"0x{r:064x}"

        def minted():
            return [lg for lg in c.logs(c.C["Claims"], SHARES_MINTED) if lg["topics"][1] == round_topic]
        shares = wait(f"the keeper's mint of chain round {r}'s shares", minted, MINT_WAIT)[0]
        words = [int(shares["data"][2 + i:66 + i], 16) for i in (0, 64)]
        paid = {}
        for lg in c.logs(c.C["Claims"], VALIDATOR_PAID):
            if lg["topics"][1] == round_topic:
                paid[c.name("0x" + lg["topics"][2][-40:])] = int(lg["data"][2 + 64:2 + 128], 16)  # (payout, paid, cut, pot)
        return dataclasses.replace(read, scores=scores, members=members,
                                   validator_pay={"validators_wei": words[0], "treasury_wei": words[1], "paid_wei": paid})

    def offers_at_end(self, r: int) -> dict[str, dict[str, tuple[int, int]]]:
        """Each node's offers at the end of chain round r as discovery lists
        them, except a node down in that round: discovery cannot list it, and
        a fault withdraws nothing, so its offers in force stand."""
        out = self.listing()
        for o in self.s.orchestrators:
            if self.s.down(o.name, r - self.first + 1):
                out[o.name] = dict(self.offers.get(o.name, {}))
        return out

    def wait_round_end(self, r: int) -> None:
        """Wait for chain round r to end, starting a stopped keeper again and
        reading the explorer at every look while the round is open."""
        def ended() -> bool:
            self.keeper_back()
            self.look_explorer()
            return c.current_round() > r
        late = self.s.faults[self.keeper_due[0]].late_blocks if self.keeper_due else 0
        wait(f"chain round {r} to end", ended, ROUND_WAIT + 2 * late)
        if c.current_round() != r + 1:
            raise c.Failed(f"chain round {r + 1} also ended before chain round {r}'s end was read: the next round's"
                           " work would run in a later chain round")

    # --- faults ---------------------------------------------------------------------

    def fault(self, r: int, f: scenario.Fault, act: str) -> None:
        """Step 1 of file round r: f's node killed or started again, or the
        keeper stopped. A wait that reaches the end of the chain round stops
        the run, naming the fault."""
        i = self.s.faults.index(f)
        here = self.chain_round
        name = f"the fault of {f.node or 'the keeper'} from round {f.from_round}"

        def before_the_round_ends(what: str, ready) -> None:
            def done():
                if c.current_round() > here:
                    raise c.Failed(f"{name}: chain round {here} ended before {what}")
                if not ready():
                    return False
                if c.current_round() > here:  # ready only once the round had ended
                    raise c.Failed(f"{name}: chain round {here} ended before {what}")
                return True
            try:
                wait(what, done, ROUND_WAIT)
            except c.Failed as failed:
                raise c.Failed(f"{name}: {failed}") from None
        if f.service == scenario.KEEPER_SERVICE:
            c.stop("keeper")
            self.down[i] = {"service": f.service, "stopped_chain_round": here, "stopped_block": c.block_number(),
                            "started_block": None, "length_blocks": None}
            self.keeper_due = (i, self.round_start + scenario.ROUND_BLOCKS + f.late_blocks)
            self.say(f"    the keeper stopped in chain round {here}, at block {self.down[i]['stopped_block']};"
                     f" it starts again at block {self.keeper_due[1]}")
            return
        node = f.node
        offers = self.offered_by(node)
        if act == "stop":
            self.down[i] = self.kill(node, here)
            def dropped() -> bool:
                if self.listed() & offers:
                    return False
                self.refresh_engines()
                return True
            before_the_round_ends(f"discovery to drop {node}'s offers and every app to read it", dropped)
            self.say(f"    {node} stopped in chain round {here} at block {self.down[i]['stopped_block']}, holding"
                     f" {len(self.down[i]['candidates'])} unredeemed ticket(s); discovery no longer lists it")
            return
        seen = self.down[i]
        seen["started_block"], seen["started_chain_round"] = c.block_number(), here
        o = next(o for o in self.s.orchestrators if o.name == node)
        self.start_orchestrator(o, self.node_bin, self.pw)
        before_the_round_ends(f"discovery to list {node}'s offers again", lambda: offers <= self.listed())
        url = self.url(node)
        apps = {x.capability for x in o.offers}

        def engines_see() -> bool:
            self.refresh_engines()
            return all(any(r.orchestrator_url == url for a in apps for r in engine.discovery.candidates(a))
                       for engine, _, _ in self.engines.values())
        before_the_round_ends(f"every app to see {node} again", engines_see)
        self.say(f"    {node} started again in chain round {here}, after block {seen['started_block']}; listed again")

    def kill(self, node: str, here: int) -> dict:
        """Kill node's process as the demo's restart does (SIGKILL), wait for
        it to be gone, then read the stop block: no transaction the node sent
        is mined after it unless it was sent before. Its redeemer database is
        copied, read-only, beside the run's logs, and its unredeemed tickets
        read from the copy: each one's payer, face, creation round and
        signature."""
        import shutil
        import signal
        import sqlite3
        p = c.PROCS.pop(f"orchestrator-{node}")
        with contextlib.suppress(ProcessLookupError):
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        stopped = c.block_number()
        at = c.RUN / "logs" / f"orchestrator-{node}-at-stop-{here}"
        at.mkdir(parents=True, exist_ok=True)
        for part in (c.RUN / f"orchestrator-{node}").glob("payments.sqlite*"):
            shutil.copy2(part, at / part.name)
        db = sqlite3.connect(f"file:{at / 'payments.sqlite'}?mode=ro", uri=True)
        try:
            rows = db.execute("SELECT payer_address, face_value, creation_round, sig FROM winning_tickets"
                              " WHERE redeemed_at IS NULL ORDER BY seq").fetchall()
        finally:
            db.close()
        payers = {c.ADDR[a.name].lower(): a.name for a in self.s.apps}
        held = [{"app": payers.get(payer.lower(), payer), "sig": bytes(sig).hex(),
                 "face_micro_usdc": int.from_bytes(face, "big") if isinstance(face, bytes) else int(face),
                 "created_chain_round": int(created)} for payer, face, created, sig in rows]
        return {"service": scenario.NODE_SERVICE, "stopped_chain_round": here, "stopped_block": stopped,
                "started_block": None, "started_chain_round": None, "candidates": held}

    def refresh_engines(self) -> None:
        """Each app's Builder Core reads discovery again now, all at once."""
        async def all_of():
            await asyncio.gather(*[engine.discovery.refresh() for engine, _, _ in self.engines.values()])
        self.loop.run_until_complete(all_of())

    def keeper_back(self) -> None:
        """Start a stopped keeper again once its round has lasted 50 + late_blocks blocks."""
        if self.keeper_due and c.block_number() >= self.keeper_due[1]:
            i, _ = self.keeper_due
            self.keeper_due = None
            self.down[i]["started_block"] = c.block_number()
            c.start("keeper", self.keeper)
            self.say(f"    the keeper started again at block {self.down[i]['started_block']}")

    def fault_record(self) -> list[dict]:
        """run.json's faults, in the file's order, once the drain has ended:
        each node's stop and start, its candidates, and its cohort with each
        ticket's end, from every FeeSettled matched by the signature in its
        redemption (record.cohort); a ticket in the cohort of a fault that
        stopped earlier is in no later one, whatever the file's order. Each
        keeper fault's round length, measured."""
        every = c.settlements()
        out, taken = {}, set()
        for i in sorted(range(len(self.s.faults)), key=lambda i: self.s.faults[i].from_round):
            f = self.s.faults[i]
            seen = self.down.get(i, {})
            first = self.first
            if f.service == scenario.KEEPER_SERVICE:
                length = seen.get("length_blocks")
                out[i] = {"service": f.service, "from_round": f.from_round,
                          "stopped_chain_round": seen.get("stopped_chain_round", first + f.from_round - 1),
                          "stopped_block": seen.get("stopped_block"), "started_block": seen.get("started_block"),
                          "length_blocks": length, "late_blocks": None if length is None else length - scenario.ROUND_BLOCKS}
                continue
            mine = {x["sig"]: {"block": x["block"], "by": "node"}
                    for x in every if c.name(x["node"]) == f.node}
            candidates = [x for x in seen.get("candidates", []) if x["sig"] not in taken]
            dropped, tickets = ([], []) if seen.get("started_block") is None else record.cohort(
                candidates, mine, seen["stopped_block"], seen["started_block"], seen["started_chain_round"])
            taken |= {x["sig"] for x in tickets}
            out[i] = {"service": f.service, "node": f.node, "from_round": f.from_round, "back_round": f.back_round,
                      "stopped_chain_round": seen.get("stopped_chain_round", first + f.from_round - 1),
                      "started_chain_round": seen.get("started_chain_round") or first + f.back_round - 1,
                      "stopped_block": seen.get("stopped_block"), "started_block": seen.get("started_block"),
                      "candidates": len(dropped) + len(tickets), "dropped": dropped, "cohort": tickets,
                      "by_state": record.by_state(tickets)}
        return [out[i] for i in range(len(self.s.faults))]

    @staticmethod
    def faults_said(faults: list[dict]) -> list[str]:
        out = []
        for f in faults:
            if f["service"] == scenario.KEEPER_SERVICE:
                out.append(f"  the keeper's fault of round {f['from_round']}: the round lasted {f['length_blocks']} blocks,"
                           f" {f['late_blocks']} late")
                continue
            states = ", ".join(f"{k} {len([x for x in f['cohort'] if x['state'] == k])}" for k in record.STATES)
            down = (f"round {f['from_round']}" if f["back_round"] == f["from_round"] + 1 else
                    f"rounds {f['from_round']} to {f['back_round'] - 1}")
            out.append(f"  {f['node']} down in {down}, back in round {f['back_round']}: stopped at block"
                       f" {f['stopped_block']}, started after block {f['started_block']}; {f['candidates']} unredeemed at"
                       f" the stop, {len(f['dropped'])} of them settled by then; cohort {states}")
        return out

    def explorer_doc(self, r: int, block: int) -> dict | None:
        """The explorer's page of chain round r, once it shows the round read
        at `block` or later; else None."""
        doc = self.explorer_json(f"/rounds/{r}.json")
        if not doc or doc.get("block") is None or doc["block"] < block or doc.get("nodes") is None:
            return None
        if doc.get("computed") is None or doc["computed"].get("capped_wei") is None:
            return None
        return doc

    def explorer_round(self, r: int, block: int) -> dict:
        """The explorer's figures of chain round r, read at `block` or later,
        waited for; empty when it never shows them."""
        try:
            doc = wait(f"the explorer's round {r} at block {block}", lambda: self.explorer_doc(r, block), EXPLORER_WAIT, every=2)
        except ExplorerStopped:
            raise
        except c.Failed as e:
            self.say(f"  {e}")
            return {"fees_micro_usdc": {}, "stake_wei": {}, "eligible_wei": {}, "capped_wei": None,
                    "fee_share_ppm": {}, "stake_share_ppm": {}}
        return self.explorer_figures(doc)

    def explorer_figures(self, doc: dict) -> dict:
        """The explorer's fees, stake and eligible reward for each node in a
        round, and its capped amount; a figure it did not show is null."""
        names = {c.ADDR[o.name].lower(): o.name for o in self.s.orchestrators}
        out = {"fees_micro_usdc": {}, "stake_wei": {}, "eligible_wei": {}, "capped_wei": doc["computed"]["capped_wei"],
               "fee_share_ppm": {}, "stake_share_ppm": {}}
        for n in doc["nodes"]:
            name = names.get(n["address"].lower())
            if name:
                out["fees_micro_usdc"][name] = int(n["fees_usdc_micro"]) if n.get("fees_usdc_micro") is not None else None
                out["stake_wei"][name] = n.get("stake_wei")
                out["eligible_wei"][name] = (n.get("computed") or {}).get("eligible_wei")
                for field in ("fee_share_ppm", "stake_share_ppm"):
                    out[field][name] = int(n[field]) if n.get(field) is not None else None
        return out

    def buy_back(self) -> dict | None:
        """[buyback]: one buy and burn after the drain (burn.py), or None; on
        schedule, every step the run made, with what is held at the end."""
        import burn
        if self.bb is not None:
            self.bb["held_after_micro_usdc"] = burn.held()
            return self.bb
        return burn.buy(self.s.buyback, self.say) if self.s.buyback else None

    # --- the calendar and the market ------------------------------------------------

    def announce_group(self, a: scenario.Announcement) -> dict:
        """lp2-params announce, as the Parameters' authority, in this chain
        round: succeeded when it counts from seven rounds on, else refused
        with the contract's code."""
        r = c.current_round()
        if r != self.chain_round:
            raise c.Failed(f"the {a.group} announcement of round {a.round} would be sent in chain round {r},"
                           f" not {self.chain_round}")
        out = c.sh([str(c.RUN / "bin" / "lp2-params"), "--rpc-url", c.RPC, "--parameters-address", c.C["Parameters"],
                    "--round-clock-address", c.C["RoundClock"], "--keystore-file", str(self.keys["G"]),
                    "--keystore-password-file", str(c.RUN / "pw"), "announce", a.group, *map(str, a.values)], check=False)
        refused = [line for line in out.splitlines() if line.startswith("refused: ")]
        if refused:
            return {"outcome": "refused", "code": refused[-1].split()[1]}
        if f"counts from round {r + NOTICE}" not in out:
            raise c.Failed(f"lp2-params announce {a.group}: {out[-300:]}")
        self.say(f"    announced {a.group} {' '.join(map(str, a.values))} in chain round {r}, in force from chain round"
                 f" {r + NOTICE}")
        return {"outcome": "succeeded", "code": None}

    def scheduled(self, action: str, round_: int | None, r: dict, refused: dict | None = None,
                  bought: dict | None = None) -> dict:
        """A buyback step as run.json records it on schedule, from its receipt."""
        import burn
        block = int(r["blockNumber"], 16)
        step = {"action": action, "round": round_, "chain_round": c.current_round(block), "time": burn.bb.block_time(r),
                "block": block, "index": int(r["transactionIndex"], 16), "refused": refused, "bought": bought}
        if action == "buy":
            step["tickets_before"] = {}
        return step

    def seed_market(self) -> dict:
        """At setup: each trader funded with what its trades send (fresh mock
        USDC and the deployer's genesis LPT), the pool seeded with the file's
        reserves and poked. run.json's `buyback`, so far."""
        import burn
        s, deployer, tp = self.s, c.KEY["deployer"], c.C["TestPool"]
        for x in s.traders:
            usdc, lpt = sum(t.usdc_micro_usdc for t in x.trades), sum(t.lpt_wei for t in x.trades)
            if usdc:
                c.send(deployer, c.C["MockUSDC"], "mint(address,uint256)", c.ADDR[x.name], usdc)
            if lpt:
                c.send(deployer, c.C["TestLPT"], "transfer(address,uint256)", c.ADDR[x.name], lpt)
        usdc, lpt_wei = s.buyback.pool_usdc_micro_usdc, s.buyback.pool_lpt * scenario.LPT_WEI
        c.send(deployer, c.C["MockUSDC"], "mint(address,uint256)", tp, usdc)
        c.send(deployer, c.C["TestLPT"], "transfer(address,uint256)", tp, lpt_wei)
        steps = [self.scheduled("seed", None, c.send(deployer, tp, "mint(address)", c.ADDR["deployer"]))]
        poked = c.send(deployer, c.C["Buyback"], "poke()", gas=burn.bb.GAS)
        steps.append(self.scheduled("poke", None, poked, burn.bb.refusal_of(poked)))
        self.market_read = None
        return {"pool_usdc_micro_usdc": usdc, "pool_lpt_wei": str(lpt_wei),
                "split_millionths": {k: int(c.PARAMS[f"buyback_{k}_ppm"]) for k in ("burn", "treasury", "validator")},
                "held_before_micro_usdc": burn.held(), "steps": steps, "held_after_micro_usdc": burn.held()}

    def trade(self, r: int, who: str, x: scenario.Trade) -> dict:
        """One trade as its trader: its input sent to the pool, then swap() for
        v2's getAmountOut at the reserves just before it, as a router fills
        it in, or mint(). Its act line."""
        bb = __import__("burn").bb
        key, me, tp = c.KEY[who], c.ADDR[who], c.C["TestPool"]
        usdc_reserve, lpt_reserve = bb.reserves()
        received = {}
        if x.act == "swap":
            pay, (ri, ro) = (x.usdc_micro_usdc, (usdc_reserve, lpt_reserve)) if x.usdc_micro_usdc else (x.lpt_wei, (lpt_reserve, usdc_reserve))
            out = pay * 997 * ro // (ri * 1000 + pay * 997)
            if out == 0:
                raise c.Failed(f"{who}'s trade of round {r}, {x.inputs()}, would receive nothing")
            token = c.C["MockUSDC"] if x.usdc_micro_usdc else c.C["TestLPT"]
            c.send(key, token, "transfer(address,uint256)", tp, pay)
            # out is LPT for USDC in, USDC for LPT in
            lpt_out = bool(x.usdc_micro_usdc)
            a0, a1 = ((0, out) if bb.usdc_is_0() else (out, 0)) if lpt_out else ((out, 0) if bb.usdc_is_0() else (0, out))
            got = c.send(key, tp, "swap(uint256,uint256,address,bytes)", a0, a1, me, "0x")
            received = {"lpt_out_wei": str(out)} if lpt_out else {"usdc_out_micro_usdc": out}
        else:
            c.send(key, c.C["MockUSDC"], "transfer(address,uint256)", tp, x.usdc_micro_usdc)
            c.send(key, c.C["TestLPT"], "transfer(address,uint256)", tp, x.lpt_wei)
            got = c.send(key, tp, "mint(address)", me)
        step = self.scheduled(x.act, r, got)
        return record.trade_line(r, who, x, step, received)

    def market(self, r: int | None, trades: list[tuple[str, scenario.Trade]]) -> list[dict]:
        """Step 6: the chain's clock one TWAP interval on (the latest block's
        time plus it), each trade, one buy() and a poke() when the buy was
        refused, all in this chain round. The trades' lines; the round's
        `market` is kept for its read."""
        import burn
        bb = burn.bb
        here = self.chain_round
        latest = int(c.rpc("eth_getBlockByNumber", ["latest", False])["timestamp"], 16)
        c.rpc("evm_setNextBlockTimestamp", [latest + int(c.PARAMS["buyback_twap_seconds"])])
        lines = [self.trade(r, who, x) for who, x in trades]
        bought = c.send(c.KEY["deployer"], c.C["Buyback"], "buy()", gas=bb.GAS)
        refused = bb.refusal_of(bought)
        got = None if refused else {k: (int(v) if k.endswith("micro_usdc") else v) for k, v in bb.bought_of(bought).items()}
        buy = self.scheduled("buy", r, bought, refused, got)
        at = (buy["block"], buy["index"])
        every = c.settlements()
        settled = [x for x in every if x["round"] == here and (x["block"], x["index"]) < at]
        for x in settled:
            buy["tickets_before"][str(x["gross"])] = buy["tickets_before"].get(str(x["gross"]), 0) + 1
        buy["tickets_before"] = dict(sorted(buy["tickets_before"].items(), key=lambda kv: int(kv[0])))
        self.bb["steps"].append(buy)
        poke = None
        if refused:
            poked = c.send(c.KEY["deployer"], c.C["Buyback"], "poke()", gas=bb.GAS)
            poke = self.scheduled("poke", r, poked, bb.refusal_of(poked))
            self.bb["steps"].append(poke)
        for step in [*lines, buy, *([poke] if poke else [])]:
            if step["chain_round"] != here:
                raise c.Failed(f"the market step of chain round {here} spilled into chain round {step['chain_round']}")
        usdc, lpt = bb.reserves()
        # What is held just after the buy: the Broker's figure at the buy's
        # block, less any ticket settled later in that block, so a ticket
        # redeemed after the buy is not counted before it (`tickets_before`).
        held = c.call(c.C["Broker"], "networkHeld()", block=buy["block"]) - sum(
            x["network_amount"] for x in every if x["block"] == buy["block"] and x["index"] > buy["index"])
        self.market_read = {"usdc_micro_usdc": usdc, "lpt_wei": str(lpt), "spot_micro_usdc": record.spot(usdc, lpt),
                            "buy": {k: got[k] for k in record.MARKET_BUY} if got else None, "refused": refused,
                            "poke_refused": poke["refused"] if poke else None, "held_micro_usdc": held}
        said = (f"bought {c.lpt(got['lpt_out_wei'])} LPT for {got['usdc_in_micro_usdc']:,} micro-USDC" if got
                else f"buy refused {refused['code']}")
        self.say(f"    market, chain round {here}: {len(lines)} trade(s); {said}; spot {usdc * 10**18 // lpt / 10**6:,.6f}"
                 f" USDC per LPT; {held:,} micro-USDC held")
        return lines

    def chain_totals(self) -> dict:
        """From one read of the Broker's settlements: the number of FeeSettled
        and the settled total for each payer and node, each node's node
        amounts (the part of each ticket the fee cut gives it, R-03), and the
        gas the settlement transactions used, from one receipt each."""
        by, node_amount, network = {}, {}, {}
        txs = []
        for x in c.settlements():
            shares = network.setdefault(x["round"], {})
            shares[(x["gross"], x["network_amount"])] = shares.get((x["gross"], x["network_amount"]), 0) + 1
            node_amount[c.name(x["node"])] = node_amount.get(c.name(x["node"]), 0) + x["node_amount"]
            pair = by.setdefault((c.name(x["payer"]), c.name(x["node"])), [0, 0])
            pair[0] += 1
            pair[1] += x["gross"]
            if x["tx"] not in txs:
                txs.append(x["tx"])
        gas = sum(int(c.receipt(tx)["gasUsed"], 16) for tx in txs)
        return {"by_payer_node": by, "node_amount": node_amount, "transactions": len(txs), "gas": gas,
                "network_by_round": network}

    def finish(self) -> dict:
        """What the explorer showed at the end: the block its index reached
        beside the block the last round ended at, and the name it shows for
        each account it lists. Each gateway's own record must by then show
        every paid call at its FeeSettled, or the run stops."""
        target = self.ended_block

        def caught_up():
            doc = self.explorer_json("/network.json")
            return doc if doc and doc.get("block") is not None and doc["block"] >= target else None
        try:
            wait(f"the explorer's index to reach block {target}", caught_up, EXPLORER_WAIT, every=2)
        except ExplorerStopped:
            raise
        except c.Failed:
            pass
        network = self.explorer_json("/network.json") or {}
        pages = [("/orchestrators.json", "orchestrators"), ("/apps.json", "apps")]
        # Each node's page lists its holders.
        pages += [(f"/orchestrators/{c.ADDR[o.name]}.json", "holders") for o in self.s.orchestrators]
        names = {}
        for row in network.get("traders") or []:  # Network lists the pool's traders
            for n in self.names():
                if row.get("address", "").lower() == c.ADDR[n].lower():
                    names[n] = row.get("label")
        for path, key in pages:
            for row in (self.explorer_json(path) or {}).get(key) or []:
                for n in self.names():
                    if row.get("address", "").lower() == c.ADDR[n].lower():
                        names[n] = row.get("label")
        settlements = self.joined_settlements() if self.gateways else []
        for g in self.gateways.values():
            try:
                self.say("  " + g.records_complete(settlements))
            except (RuntimeError, gateway_app.Unattributable) as error:
                raise c.Failed(str(error)) from None
        return {"block": network.get("block") or 0, "chain_block": target, "names": names}

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.loop.run_until_complete(self.stack.aclose())
        self.loop.close()
        c.cleanup()
