"""A gateway app: an app whose jobs go through the unmodified inference
gateway, each task a short chain of chat calls, each call carrying the
answers before it, as an agent's loop does.

The gateway runs at its pin (upstream.py) as its own process, one for each
gateway app, in the environment its own uv.lock makes, with the documented
settings and its own database. It is started through its own
create_app(engine_factory=...), which is the gateway's way of passing in
the Builder Core engine; ours is the gateway's own build_engine with two
parts given:

- a selection policy that holds Builder Core to the node the app's route
  named for the call, as live.py's OnlyNode does for an embedded app. The
  name crosses into the gateway's process with the call itself, as the
  header SIMULATOR_NODE; a call without it, or sent while another is in
  flight, is refused before the gateway sees it, so the gateway takes one
  call at a time;
- a usage source that reads the Broker's FeeSettled for the app's payer, so
  the gateway's own record of what the network charged shows the settled
  fee. Without a join by the signer's session, each node's settlements, in
  chain order, are paired with the paid payment sessions of the calls Builder
  Core ran at that node, in the order it ran them: that holds while each call
  pays one near-certain ticket and the next call waits for it, which the
  scenario reader holds a gateway app to.

The Batteries address and token the gateway requires at start point at a
port where nothing listens: with the usage source given, nothing reads
them, and Batteries never runs.

Each offer of the tiny-model runner is a registration of the demos' model
server (llama.cpp with the tiny model, one for the run) with its node, by
heartbeat through the pinned gateway SDK's register_runner, with the runner
contract's envelope in its metadata: what makes the gateway select it.

Three ways in:

    <gateway's python> gateway_app.py serve <port>    the gateway, with the parts above
    <run's python> gateway_app.py offer <node url> <secret file> <capability> <price USD> <capacity> <model url>
    import gateway_app                                 live.py's side: GatewayApp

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
from pathlib import Path

MODEL = "smollm2-135m"  # the model name the gateway's route and the runner's envelope share
NODE_HEADER = "simulator-node"  # the header naming the node a call is held to
MAX_TOKENS = 24  # each call's answer, short: the tiny model on CPU
PROMPTS = ("Say hello to the testnet in one short sentence.", "Now say the same thing in fewer words.",
           "Now in one word.", "Now translate that word to French.")
STAND_INS = ("A gateway app is the unmodified inference gateway, one process for each, started through its own"
             " create_app(engine_factory=...) with a selection policy that holds Builder Core to the node the app's"
             " route named, and a usage source that reads the Broker's FeeSettled for the app's payer",
             "The inference gateway's Batteries address and token point at a closed port; Batteries never runs",
             "The gateway's usage source pairs each node's settlements, in chain order, with the paid calls Builder"
             " Core ran at that node, in order: no join by the signer's session",
             "The gateway's own retail price is zero for the tiny model; the simulator records no retail price",
             "Each tiny-model offer registers the demos' one model server with its node, by heartbeat, with the"
             " runner contract's envelope in its metadata")
READY_WAIT = 120  # seconds: the gateway's start, its engine's first discovery poll included


# --- inside the gateway's process ---------------------------------------------

def fee_settled(rpc: str, broker: str, topic: str, payer: str) -> list[dict]:
    """The Broker's FeeSettled for the payer, in chain order: each one's id
    (transaction and log index), node address and gross."""
    payer_topic = "0x" + payer.lower().removeprefix("0x").rjust(64, "0")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_getLogs", "params": [
        {"address": broker, "fromBlock": "0x0", "toBlock": "latest", "topics": [topic, None, None, payer_topic]}]})
    request = urllib.request.Request(rpc, data=body.encode(), headers={"content-type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as r:
        logs = json.loads(r.read())["result"]
    logs.sort(key=lambda lg: (int(lg["blockNumber"], 16), int(lg["logIndex"], 16)))
    # FeeSettled: round, node and payer indexed; the data's words are the ticket hash, the gross, ...
    return [{"id": f"{lg['transactionHash']}:{int(lg['logIndex'], 16)}", "node": "0x" + lg["topics"][2][-40:],
             "gross": int(lg["data"][2 + 64:2 + 128], 16)} for lg in logs]


def serve(port: int) -> None:
    """The unmodified gateway on 127.0.0.1:port, with our engine factory, and
    the simulator's two reads beside it: /simulator/offers (the runners its
    Builder Core sees now) and /simulator/call (the last call's status and
    the Builder Core job it ran, or null when it ran none, once the gateway
    has finished it)."""
    import asyncio
    from dataclasses import replace
    from datetime import UTC, datetime
    from decimal import Decimal

    import uvicorn
    from inference_gateway.app import create_app
    from inference_gateway.backends.discovery import ContractSelection, FilteredDiscovery
    from livepeer_builder import ActorContext, BuilderEngine, EngineSettings
    from livepeer_builder.contracts.costs import UsagePage, UsageRow
    from livepeer_builder.runtime.assembly import EngineSupply

    env = os.environ
    nodes = {url: address.lower() for url, address in json.loads(env["SIMULATOR_NODES"]).items()}
    held: dict = {"node": None, "busy": False, "last": None, "engine": None, "actor": None}

    class OnlyNamedNode:
        """Builder Core's selection policy: only the runners of the node the call in flight names."""

        def order(self, candidates, request):
            return [r for r in candidates if r.orchestrator_url == held["node"]]

    async def jobs_in_order() -> list:
        """Every job of the gateway's actor, oldest first."""
        engine, actor = held["engine"], held["actor"]
        out, before = [], None
        while True:
            page = list(await engine.jobs.list_jobs(actor, limit=200, before=before))
            out += page
            if len(page) < 200:
                return sorted(out, key=lambda j: j.created_at)
            before = min(j.created_at for j in page)

    class BrokerUsage:
        """A usage source of the Broker's settlements for the payer: at each
        node, its FeeSettled in chain order paired with the paid sessions of the
        calls run there, in order."""

        async def page(self, cursor, limit=1000):
            if held["engine"] is None:
                return UsagePage(items=())
            sessions: dict[str, list] = {}
            for job in await jobs_in_order():
                for attempt in sorted(job.attempts, key=lambda a: a.number):
                    node = nodes.get(attempt.orchestrator_url or "")
                    for session in attempt.sessions:
                        if node and session.payment_state == "paid":
                            sessions.setdefault(node, []).append((session.manifest_id, attempt.allocation_id))
            events: dict[str, list] = {}
            for event in fee_settled(env["SIMULATOR_RPC_URL"], env["SIMULATOR_BROKER"], env["SIMULATOR_FEE_TOPIC"],
                                     env["SIMULATOR_PAYER"]):
                events.setdefault(event["node"], []).append(event)
            now = datetime.now(UTC)
            rows = [UsageRow(id=e["id"], event_id=e["id"], status="applied", manifest_id=manifest,
                             allocation_id=allocation, payment_session_id=e["id"], request_id=None, pipeline=None,
                             computed_fee_eth=None, computed_fee_usd=Decimal(e["gross"]) / 10**6, currency="USD",
                             created_at=now)
                    for node, mine in events.items() for e, (manifest, allocation) in zip(mine, sessions.get(node, []))]
            return UsagePage(items=tuple(rows))

    async def engine_factory(settings, policy):
        """The gateway's build_engine, with our selection policy inside its
        contract filter and our usage source."""
        def decorate(parts):
            return replace(parts,
                           selection=ContractSelection(OnlyNamedNode(), policy.contract, policy.approvals),
                           discovery_source=FilteredDiscovery(parts.discovery_source,
                                                              frozenset(r.capability for r in settings.routes),
                                                              settings.approved_orchestrators))
        engine = await BuilderEngine.create(EngineSettings.from_env(), supply=EngineSupply(usage_source=BrokerUsage()),
                                            decorate=decorate)
        held["engine"] = engine
        held["actor"] = ActorContext(actor_id=settings.actor_id, application_id=settings.application_id,
                                     permissions=frozenset({"discover", "jobs.read"}))
        return engine

    async def answer(send, status: int, value) -> None:
        body = json.dumps(value).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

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
                {"node": r.orchestrator_url, "app": r.app,
                 "price": int(r.price_info.price) if r.price_info and r.price_info.price is not None else None}
                for r in runners])
        if path == "/simulator/call":
            # The gateway may still be finishing a call after its answer is sent: wait for it.
            for _ in range(600):
                if not held["busy"]:
                    break
                await asyncio.sleep(0.05)
            return await answer(send, 200 if not held["busy"] else 503, held["last"])
        if path != "/v1/chat/completions":
            return await gateway(scope, receive, send)
        node = dict(scope["headers"]).get(NODE_HEADER.encode())
        if node is None or held["busy"]:
            return await answer(send, 409, {"error": "one call at a time, each naming its node"})
        held.update(busy=True, node=node.decode(), last=None)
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
            held.update(busy=False, node=None,
                        last={"status": status[0] if status else None, "job": job.model_dump(mode="json") if ran else None})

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

def get(url: str, headers: dict | None = None, body: dict | None = None, timeout: float = 10):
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
    """One gateway app's gateway process and its conversation."""

    def __init__(self, name: str, capability: str, port: int, python: Path, run: Path):
        self.name, self.capability, self.port, self.python, self.run = name, capability, port, python, run
        self.base = f"http://127.0.0.1:{port}"
        self.messages: list[dict] = []
        self.key = ""

    def environment(self, signer: str, discovery: str, closed_port: int, chain: dict) -> dict:
        """The gateway's documented settings for this app, and ours for the usage source."""
        import base64
        env = {k: v for k, v in os.environ.items() if not k.startswith(("LPB_", "GATEWAY_", "PYTHON", "VIRTUAL_ENV"))}
        return {**env, "PYTHONNOUSERSITE": "1",
                "GATEWAY_BACKEND": "livepeer", "GATEWAY_ACCOUNTING_DB": str(self.run / f"gateway-{self.name}.db"),
                "GATEWAY_MODEL_ROUTES": json.dumps([{"name": MODEL, "capability": self.capability,
                                                     "disable_thinking": False}]),
                "GATEWAY_MAX_ATTEMPTS": "1", "GATEWAY_TIMEOUT_SECONDS": "120",
                "LPB_DATABASE_URL": f"sqlite+aiosqlite:///{self.run / f'gateway-builder-{self.name}.db'}",
                "LPB_ALLOCATION_MODE": "per_application", "LPB_SIGNER_URL": signer, "LPB_DISCOVERY_URL": discovery,
                "LPB_DISCOVERY_INTERVAL_S": "1",
                "LPB_BATTERIES_URL": f"http://127.0.0.1:{closed_port}", "LPB_BATTERIES_TOKEN": "not-used",
                "LPB_SHARED_PAYMENT_KEY": f"local-{self.name}", "LPB_SHARED_ALLOCATION_ID": f"local-{self.name}",
                "LPB_SECRET_KEY": base64.urlsafe_b64encode(os.urandom(32)).decode(),
                "LPB_MAX_PAID_ATTEMPTS": "1", "LPB_COST_SYNC_INTERVAL_S": "5",
                "SIMULATOR_RPC_URL": chain["rpc"], "SIMULATOR_BROKER": chain["broker"],
                "SIMULATOR_FEE_TOPIC": chain["fee_topic"], "SIMULATOR_PAYER": chain["payer"],
                "SIMULATOR_NODES": json.dumps(chain["nodes"])}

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
            if get(self.base + "/readyz", timeout=2)[0] == 200:
                return
            time.sleep(1)
        raise RuntimeError(f"{self.name}'s gateway was not ready within {READY_WAIT} s; see logs/gateway-{self.name}.log")

    def offers(self) -> set | None:
        """Each (node url, capability, price) its Builder Core sees now."""
        status, got = get(self.base + "/simulator/offers", timeout=5)
        return {(x["node"], x["app"], x["price"]) for x in got} if status == 200 else None

    def call(self, step: int, url: str, timeout: float) -> tuple[int | None, dict | None]:
        """One step of the app's task, held to the node at url: the chat call
        with the conversation so far, a new one at step 1. Its HTTP status, and
        the Builder Core job the gateway ran for it (None when it ran none)."""
        if step == 1:
            self.messages = []
        self.messages.append({"role": "user", "content": PROMPTS[(step - 1) % len(PROMPTS)]})
        status, got = get(self.base + "/v1/chat/completions",
                          {"authorization": f"Bearer {self.key}", NODE_HEADER: url},
                          {"model": MODEL, "max_tokens": MAX_TOKENS, "messages": self.messages}, timeout=timeout)
        if status == 200:
            self.messages.append({"role": "assistant", "content": got["choices"][0]["message"]["content"] or ""})
        done, last = get(self.base + "/simulator/call", timeout=60)
        if done != 200:
            raise RuntimeError(f"{self.name}'s gateway did not finish step {step}'s call: {done} {str(last)[:200]}")
        return status, (last or {}).get("job")

    def wholesale(self) -> str:
        """The gateway's own record of what the network charged its calls, in a line."""
        status, got = get(self.base + f"/v1/gateway/requests?start_time={int(time.time()) - 86400}&limit=1000",
                          {"authorization": f"Bearer {self.key}"})
        if status != 200:
            return f"{self.name}'s gateway did not give its requests: {status} {str(got)[:200]}"
        rows = got.get("data", [])
        observed = [r for r in rows if r.get("wholesale_status") == "observed"]
        total = sum(float(r.get("wholesale_amount") or 0) for r in observed)
        return (f"{self.name}'s gateway records {len(rows)} request(s), {len(observed)} with the network's charge"
                f" observed, {total:,.6f} USD in all")


if __name__ == "__main__":
    way, *args = sys.argv[1:]
    if way == "serve":
        serve(int(args[0]))
    elif way == "offer":
        offer(*args)
    else:
        raise SystemExit(__doc__)
