"""A gateway app: an app whose jobs go through the unmodified inference
gateway, each task a short chain of chat calls, each call carrying the
answers before it, as an agent's loop does.

The gateway runs at its pin (upstream.py) as its own process, one for each
gateway app, in the environment its own uv.lock makes, with the documented
settings and its own database. It is started through its own
create_app(engine_factory=...), which is the gateway's way of passing in
the Builder Core engine. The simulator supplies the app's credentials,
selection policy and usage source.

- a credential resolver for the app's own local signer (LocalCredentials),
  shared with the embedded app path
- a selection policy that holds Builder Core to the node the app's route
  named for the call, as live.py's OnlyNode does for an embedded app. The
  name crosses into the gateway's process with the call itself, as the
  header NODE_HEADER, beside the call's own id, CALL_HEADER; a call without
  them, or sent while another is in flight, is refused before the gateway
  sees it, so the gateway takes one call at a time;
- a usage source that gives Builder Core the Broker's FeeSettled of the
  app's calls, each joined to the call it pays for: the simulator reads,
  as each paid call ends, the one winning ticket its payment left in the
  named node's redeemer database (new_ticket), and later finds the
  FeeSettled that settled that ticket by its signature (usage_rows), then
  hands the gateway those rows (/simulator/usage). Nothing is paired by
  position, and a call whose ticket cannot be told apart stops the run.

The simulator supplies both credentials and usage, so this path needs
no Batteries account or service.

Each offer of the tiny-model runner is a registration of the demos' model
server (llama.cpp with the tiny model, one for the run) with its node, by
heartbeat through the pinned gateway SDK's register_runner, with the runner
contract's envelope in its metadata: what makes the gateway select it.

Three ways in:

    <gateway's python> gateway_app.py serve <port>    the gateway, with the parts above
    <run's python> gateway_app.py offer <node url> <secret file> <capability> <price USD> <capacity> <model url> <sha256>
    import gateway_app                                 live.py's side: GatewayApp, new_ticket, usage_rows

Only the standard library is imported at the top: each way imports what its
own Python has.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

MODEL = "smollm2-135m"  # the model name the gateway's route and the runner's envelope share
NODE_HEADER = "simulator-node"  # the header naming the node a call is held to
CALL_HEADER = "simulator-call"  # the header naming the call, so its completion is read as its own
MAX_TOKENS = 24  # each call's answer, short: the tiny model on CPU
PROMPTS = ("Say hello to the testnet in one short sentence.", "Now say the same thing in fewer words.",
           "Now in one word.", "Now translate that word to French.")
STAND_INS = ("A gateway app is the unmodified inference gateway, one process for each, started through its own"
             " create_app(engine_factory=...) with a selection policy that holds Builder Core to the node the app's"
             " route named, and a usage source that gives it the Broker's FeeSettled of each of its calls",
             "The gateway's usage source joins a call to its FeeSettled by the one winning ticket the call's payment"
             " left in the node's redeemer database, read by the simulator; not by the signer's session",
             "The gateway's own retail price is zero for the tiny model; the simulator records no retail price",
             "Each tiny-model offer registers the demos' one model server with its node, by heartbeat, with the"
             " runner contract's envelope in its metadata")
READY_WAIT = 120  # seconds: the gateway's start, its engine's first discovery poll included
SLOT_WAIT = 30    # seconds: the most the named node's runner should take to show a free slot again
TICKET_WAIT = 10  # seconds: the most a paid call's ticket should take to reach the node's redeemer database
RECORD_WAIT = 60  # seconds: the most the gateway's cost sync should take to record every settled call


class LocalCredentials:
    """Each app has its own payer and loopback signer. Builder Core uses
    the token to select paid calls and the allocation to match usage. The
    signer needs no bearer authentication, so both can be the app's label."""

    async def credential(self, actor):
        from livepeer_builder.contracts.payments import PaymentKey

        label = f"local-{actor.actor_id}"
        return PaymentKey(token=label, allocation_id=label)


class Unattributable(Exception):
    """A call's payment or settlement cannot be told apart from another's: the run stops."""


# --- the join: a call, its ticket, its settlement (pure) -----------------------------

def new_ticket(before: dict[str, dict[str, int]], after: dict[str, dict[str, int]], node: str, price: int,
               booked: int) -> str | None:
    """The signature of the one ticket a call's payment left, from the
    payer's tickets in every node's redeemer database before and after the
    call, each {node: {signature: face}}. A call that booked its price left
    exactly one new ticket, at the named node, of the price; one that booked
    0 left none. Anything else is Unattributable."""
    new = [(n, sig, face) for n, mine in after.items() for sig, face in mine.items() if sig not in before.get(n, {})]
    if not booked:
        if new:
            raise Unattributable(f"a call that booked nothing left {len(new)} new ticket(s): {new}")
        return None
    if len(new) != 1:
        raise Unattributable(f"a call to {node} that booked {booked} left {len(new)} new tickets, not one: {new}")
    n, sig, face = new[0]
    if n != node or face != price:
        raise Unattributable(f"a call to {node} at {price} left its ticket at {n}, of {face}")
    return sig


def usage_rows(calls: list[dict], settlements: list[dict]) -> tuple[list[dict], list[dict]]:
    """Each paid call's FeeSettled, found by its ticket's signature: (the
    rows for the gateway's usage source, the calls not settled yet). A call
    is {"manifest", "allocation", "node", "payer", "sig", "price"}; a
    settlement {"id", "sig", "node", "payer", "gross"}. A ticket settled
    twice, or settled for another node, payer or amount, is Unattributable."""
    by_sig: dict[str, list[dict]] = {}
    for x in settlements:
        by_sig.setdefault(x["sig"], []).append(x)
    rows, pending = [], []
    for call in calls:
        got = by_sig.get(call["sig"], [])
        if not got:
            pending.append(call)
            continue
        if len(got) > 1:
            raise Unattributable(f"the ticket {call['sig'][:16]}... settled {len(got)} times")
        x = got[0]
        if (x["node"], x["payer"], x["gross"]) != (call["node"], call["payer"], call["price"]):
            raise Unattributable(f"the ticket {call['sig'][:16]}... of a call to {call['node']} at {call['price']}"
                                 f" settled at {x['node']} for {x['payer']}, {x['gross']}")
        rows.append({"id": x["id"], "manifest": call["manifest"], "allocation": call["allocation"], "gross": x["gross"]})
    return rows, pending


def paid_session(job: dict) -> tuple[str, str]:
    """(manifest id, allocation) of the one paid session of a call's job."""
    paid = [(s["manifest_id"], a["allocation_id"]) for a in job["attempts"] for s in a["sessions"]
            if s["payment_state"] == "paid"]
    if len(paid) != 1:
        raise Unattributable(f"a booked call's job {job['id']} has {len(paid)} paid sessions, not one")
    return paid[0]


# --- inside the gateway's process ---------------------------------------------

def serve(port: int) -> None:
    """The unmodified gateway on 127.0.0.1:port, with our engine factory, and
    the simulator's reads beside it: /simulator/offers (the runners its
    Builder Core sees now), /simulator/call?id= (that call's status and the
    Builder Core job it ran, once the gateway has finished it; 404 for a call
    it never took) and POST /simulator/usage (the rows the usage source gives)."""
    import asyncio
    from dataclasses import replace
    from datetime import UTC, datetime
    from decimal import Decimal
    from urllib.parse import parse_qs

    import uvicorn
    from inference_gateway.app import create_app
    from inference_gateway.backends.discovery import ContractSelection, FilteredDiscovery
    from livepeer_builder import ActorContext, BuilderEngine, EngineSettings
    from livepeer_builder.contracts.costs import UsagePage, UsageRow
    from livepeer_builder.runtime.assembly import EngineSupply

    held: dict = {"node": None, "busy": False, "calls": {}, "engine": None, "actor": None, "usage": []}

    class OnlyNamedNode:
        """Builder Core's selection policy: only the runners of the node the call in flight names."""

        def order(self, candidates, request):
            return [r for r in candidates if r.orchestrator_url == held["node"]]

    class GivenUsage:
        """A usage source of the rows the simulator gave: each a FeeSettled joined to its call."""

        async def page(self, cursor, limit=1000):
            now = datetime.now(UTC)
            return UsagePage(items=tuple(
                UsageRow(id=r["id"], event_id=r["id"], status="applied", manifest_id=r["manifest"],
                         allocation_id=r["allocation"], payment_session_id=r["id"], request_id=None, pipeline=None,
                         computed_fee_eth=None, computed_fee_usd=Decimal(r["gross"]) / 10**6, currency="USD",
                         created_at=now) for r in held["usage"]))

    async def engine_factory(settings, policy):
        """Keep the gateway's contract filter around the app's node choice."""
        def decorate(parts):
            return replace(parts,
                           selection=ContractSelection(OnlyNamedNode(), policy.contract, policy.approvals),
                           discovery_source=FilteredDiscovery(parts.discovery_source,
                                                              frozenset(r.capability for r in settings.routes),
                                                              settings.approved_orchestrators))
        supply = EngineSupply(credentials=LocalCredentials(), usage_source=GivenUsage())
        engine = await BuilderEngine.create(EngineSettings.from_env(), supply=supply, decorate=decorate)
        held["engine"] = engine
        held["actor"] = ActorContext(actor_id=settings.actor_id, tenant_id=settings.tenant_id,
                                     permissions=frozenset({"discover", "jobs.read"}))
        return engine

    async def answer(send, status: int, value) -> None:
        body = json.dumps(value).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    async def body_of(receive) -> bytes:
        out = b""
        while True:
            message = await receive()
            out += message.get("body", b"")
            if not message.get("more_body"):
                return out

    async def latest():
        if held["engine"] is None:
            return None
        got = await held["engine"].jobs.list_jobs(held["actor"], limit=1)
        return got[0] if got else None

    gateway = create_app(engine_factory=engine_factory)

    async def app(scope, receive, send):
        if scope["type"] != "http":
            return await gateway(scope, receive, send)
        path = scope["path"]
        if path == "/simulator/offers":
            engine = held["engine"]
            runners = engine.discovery.snapshot.runners if engine else ()
            return await answer(send, 200, [
                {"node": r.orchestrator_url, "app": r.app, "available": r.capacity_available,
                 "price": int(r.price_info.price) if r.price_info and r.price_info.price is not None else None}
                for r in runners])
        if path == "/simulator/usage" and scope["method"] == "POST":
            held["usage"] = json.loads(await body_of(receive))
            return await answer(send, 200, {"rows": len(held["usage"])})
        if path == "/simulator/call":
            call = parse_qs(scope["query_string"].decode()).get("id", [""])[0]
            # The gateway may still be finishing a call after its answer is sent: wait for it.
            for _ in range(600):
                if not held["busy"]:
                    break
                await asyncio.sleep(0.05)
            if held["busy"]:
                return await answer(send, 503, None)
            return await answer(send, 200, held["calls"][call]) if call in held["calls"] else \
                await answer(send, 404, None)
        if path != "/v1/chat/completions":
            return await gateway(scope, receive, send)
        headers = dict(scope["headers"])
        node, call = headers.get(NODE_HEADER.encode()), headers.get(CALL_HEADER.encode())
        if node is None or call is None or held["busy"]:
            return await answer(send, 409, {"error": "one call at a time, each naming its node and itself"})
        held.update(busy=True, node=node.decode())
        before = await latest()
        status = []

        async def sent(message):
            if message["type"] == "http.response.start":
                status.append(message["status"])
            await send(message)
        try:
            await gateway(scope, receive, sent)
        finally:
            job = await latest()
            ran = job is not None and (before is None or job.id != before.id)
            held["calls"][call.decode()] = {"status": status[0] if status else None,
                                            "job": job.model_dump(mode="json") if ran else None}
            held.update(busy=False, node=None)

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


# --- an offer of the tiny-model runner, in the run's Python -----------------------

def envelope(model_sha256: str) -> str:
    """The runner contract's envelope (v1) the gateway reads in a runner's metadata."""
    return json.dumps({"runner_contract": 1, "deployment_revision": f"sha256:{model_sha256}",
                       "endpoints": {"chat_completions": {"profile": "openai.chat.v2"}},
                       "model": {"name": MODEL, "source": "hf:bartowski/SmolLM2-135M-Instruct-GGUF"},
                       "runner_id": "llm"}, separators=(",", ":"))


def offer(node: str, secret_file: str, capability: str, price: str, capacity: str, model_url: str,
          model_sha256: str) -> None:
    """Register the model server with the node as one offer, by heartbeat,
    until SIGINT or SIGTERM, then unregister and exit 0."""
    import asyncio
    import signal

    from livepeer_gateway.live_runner import register_runner

    async def main() -> None:
        registration = await register_runner(
            node, secret=Path(secret_file).read_text().strip(), runner_url=model_url, app=capability,
            mode="single-shot", price=float(price), unit="fixed", capacity=int(capacity),
            metadata=envelope(model_sha256))
        print(f"registered {capability} at {price} USD a call, capacity {capacity}, runner {registration.runner_id}",
              flush=True)
        stop = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        await stop.wait()
        await registration.close()
    asyncio.run(main())


# --- live.py's side -----------------------------------------------------------------

def get(url: str, headers: dict | None = None, body=None, timeout: float = 10):
    """(status, the JSON answer) of a request, or (None, the error)."""
    request = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"content-type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except ValueError:
            return e.code, None
    except (urllib.error.URLError, ConnectionError, OSError, ValueError) as e:
        return None, str(e)


class GatewayApp:
    """One gateway app's gateway process, its conversation, and its paid calls."""

    def __init__(self, name: str, capability: str, port: int, python: Path, run: Path, fetch=get):
        self.name, self.capability, self.port, self.python, self.run = name, capability, port, python, run
        self.base = f"http://127.0.0.1:{port}"
        self.fetch = fetch
        self.messages: list[dict] = []
        self.key = ""
        self.paid: list[dict] = []  # each booked call: its session, node, payer, ticket and price, and its request
        self.started = int(time.time())  # the gateway's report window starts here

    def environment(self, signer: str, discovery: str) -> dict:
        """The gateway's documented settings for this app."""
        import base64
        env = {k: v for k, v in os.environ.items() if not k.startswith(("LPB_", "GATEWAY_", "PYTHON", "VIRTUAL_ENV"))}
        return {**env, "PYTHONNOUSERSITE": "1",
                "GATEWAY_BACKEND": "livepeer", "GATEWAY_ACCOUNTING_DB": str(self.run / f"gateway-{self.name}.db"),
                "GATEWAY_MODEL_ROUTES": json.dumps([{"name": MODEL, "capability": self.capability,
                                                     "disable_thinking": False}]),
                "GATEWAY_MAX_ATTEMPTS": "1", "GATEWAY_TIMEOUT_SECONDS": "120",
                "LPB_DATABASE_URL": f"sqlite+aiosqlite:///{self.run / f'gateway-builder-{self.name}.db'}",
                "LPB_SIGNER_URL": signer, "LPB_DISCOVERY_URL": discovery,
                "LPB_DISCOVERY_INTERVAL_S": "1",
                "GATEWAY_ACTOR_ID": self.name,
                "LPB_SECRET_KEY": base64.urlsafe_b64encode(os.urandom(32)).decode(),
                "LPB_MAX_PAID_ATTEMPTS": "1", "LPB_COST_SYNC_INTERVAL_S": "5"}

    def start(self, procs: dict, env: dict) -> None:
        """Its user, key and price with the gateway's own CLI, then the
        gateway, until it answers ready."""
        import subprocess

        def cli(*argv: str) -> dict:
            done = subprocess.run([str(self.python), "-m", "inference_gateway.cli", *argv], env=env, cwd=self.run,
                                  capture_output=True, text=True)
            if done.returncode != 0:
                raise RuntimeError(f"the gateway's CLI {' '.join(argv[:2])} for {self.name}: {done.stderr.strip()[-300:]}")
            return json.loads(done.stdout)
        user = cli("users", "create", self.name)["user_id"]
        self.key = cli("keys", "create", user, "--name", self.name, "--scopes", "inference,admin")["secret"]
        cli("prices", "set", "--model", MODEL, "--version", "simulator", "--input-per-million", "0",
            "--output-per-million", "0")
        log = open(self.run / "logs" / f"gateway-{self.name}.log", "a")
        procs[f"gateway-{self.name}"] = subprocess.Popen(
            [str(self.python), str(Path(__file__).resolve()), "serve", str(self.port)], cwd=self.run, env=env,
            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        end = time.time() + READY_WAIT
        while time.time() < end:
            if procs[f"gateway-{self.name}"].poll() is not None:
                break
            if self.fetch(self.base + "/readyz", timeout=2)[0] == 200:
                return
            time.sleep(1)
        raise RuntimeError(f"{self.name}'s gateway was not ready within {READY_WAIT} s; see logs/gateway-{self.name}.log")

    def seen(self) -> list[dict] | None:
        status, got = self.fetch(self.base + "/simulator/offers", timeout=5)
        return got if status == 200 else None

    def offers(self) -> set | None:
        """Each (node url, capability, price) its Builder Core sees now."""
        got = self.seen()
        return None if got is None else {(x["node"], x["app"], x["price"]) for x in got}

    def wait_for_slot(self, url: str, seconds: float = SLOT_WAIT, every: float = 0.1) -> float:
        """Wait until its Builder Core sees the node's runner with a free slot
        (a slot the call before may still hold for a moment after its answer).
        Its view of discovery may lag, so nothing relies on this: the reader
        gives a gateway app's capability room for two calls, and a refused
        call stops the run (play.py). The seconds waited; RuntimeError when
        none came free."""
        began = time.monotonic()
        while time.monotonic() - began < seconds:
            got = self.seen() or []
            if any(x["node"] == url and x["app"] == self.capability and (x["available"] is None or x["available"] > 0)
                   for x in got):
                return time.monotonic() - began
            time.sleep(every)
        raise RuntimeError(f"{self.name}'s gateway saw no free slot at {url} within {seconds:.0f} s")

    def call(self, step: int, url: str, timeout: float) -> tuple[int | None, dict | None]:
        """One step of the app's task, held to the node at url: the chat call
        with the conversation so far, a new one at step 1, under its own id.
        Its HTTP status, and the Builder Core job the gateway ran for that
        call, read by its id (None when the gateway never took it)."""
        if step == 1:
            self.messages = []
        self.messages.append({"role": "user", "content": PROMPTS[(step - 1) % len(PROMPTS)]})
        call = uuid.uuid4().hex
        status, got = self.fetch(self.base + "/v1/chat/completions",
                                 {"authorization": f"Bearer {self.key}", NODE_HEADER: url, CALL_HEADER: call},
                                 {"model": MODEL, "max_tokens": MAX_TOKENS, "messages": self.messages}, timeout=timeout)
        if status == 200:
            self.messages.append({"role": "assistant", "content": got["choices"][0]["message"]["content"] or ""})
        done, last = self.fetch(self.base + f"/simulator/call?id={call}", timeout=60)
        if done == 404:
            return status, None
        if done != 200:
            raise RuntimeError(f"{self.name}'s gateway did not finish step {step}'s call: {done} {str(last)[:200]}")
        return status, last["job"]

    def give_usage(self, settlements: list[dict]) -> list[dict]:
        """Hand the gateway the FeeSettled of each of its paid calls settled so
        far, joined by ticket (usage_rows). The calls not yet settled."""
        rows, pending = usage_rows(self.paid, settlements)
        status, got = self.fetch(self.base + "/simulator/usage", body=rows)
        if status != 200:
            raise RuntimeError(f"{self.name}'s gateway did not take its usage: {status} {str(got)[:200]}")
        return pending

    def requests(self) -> list[dict] | None:
        """Every request row the gateway's report gives since the app started,
        following its pages (at most 1,000 a page); None when a page fails."""
        from urllib.parse import quote
        out, token = [], ""
        while True:
            status, page = self.fetch(self.base + f"/v1/gateway/requests?start_time={self.started - 60}&limit=1000"
                                      + (f"&page={quote(token)}" if token else ""), {"authorization": f"Bearer {self.key}"})
            if status != 200:
                return None
            out += page.get("data", [])
            token = page.get("next_page") or ""
            if not page.get("has_more") or not token:
                return out

    def records_complete(self, settlements: list[dict], seconds: float = RECORD_WAIT) -> str:
        """Wait until the gateway's own record shows, for each paid call, the
        network's charge observed at its settled amount. A line saying so;
        RuntimeError when a call is unsettled or its record is not complete."""
        pending = self.give_usage(settlements)
        if pending:
            raise RuntimeError(f"{self.name}: {len(pending)} paid call(s) have no FeeSettled: "
                               + ", ".join(f"{c['request']} at {c['node']}" for c in pending))
        rows, _ = usage_rows(self.paid, settlements)
        want = {c["request"]: f"{r['gross'] / 10**6:.6f}" for c, r in zip(self.paid, rows)}
        end, got = time.time() + seconds, {}
        while time.time() < end:
            every = self.requests()
            if every is not None:
                got = {r["id"]: f"{float(r['wholesale_amount']):.6f}" for r in every
                       if r.get("wholesale_status") == "observed" and r.get("wholesale_amount") is not None}
                if all(got.get(k) == v for k, v in want.items()):
                    return (f"{self.name}'s gateway records the network's charge of each of its {len(want)} paid"
                            f" call(s) at its FeeSettled, {sum(r['gross'] for r in rows) / 10**6:,.6f} USD in all")
            time.sleep(2)
        missing = sorted(k for k, v in want.items() if got.get(k) != v)
        raise RuntimeError(f"{self.name}'s gateway did not record {len(missing)} paid call(s) at their FeeSettled"
                           f" within {seconds:.0f} s: {missing[:5]}")


if __name__ == "__main__":
    way, *args = sys.argv[1:]
    if way == "serve":
        serve(int(args[0]))
    elif way == "offer":
        offer(*args)
    else:
        raise SystemExit(__doc__)
