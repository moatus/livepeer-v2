"""The apps of the local demo network (demo/network): they buy jobs from the
nodes, at a bounded pace or only when asked (every_s null), and record every
finished call.

    python network_traffic.py <config.json>

Two apps, each with its own payer and signer. Subtitles sends a line of
speech to be classified, through the unmodified inference gateway. Clips asks
for media jobs and greetings, through Builder Core. Both find the nodes in the
on-chain directory. One call runs at a time.

Between each app and its signer sits a relay on loopback that passes every
request on unchanged and reads, with lp2-receipt, the ticket in each payment
the signer makes. So a call's record names the very ticket that paid for it,
and the Broker's FeeSettled for that ticket hash is its settlement. Nothing
here claims a settlement: the record says only what the app saw.

Each finished call, failed ones too, is one JSON line of activity.jsonl.
On a loopback port, GET / is a form that sends one job (request_ui.py), GET
/status says how many calls there have been and which kinds of job a node
offers now, and POST /call runs one now and answers with its record:

    {"kind": "classification", "text": "..."}        {"kind": "hello", "text": "Maya"}
    {"kind": "frame" | "metadata", "clip": "sunrise", "at_ms": 1500}

A record also says where its job came from, set here and never by the caller:
`source` is form, script (the rota) or api (POST /call), `via` is the path it
took, and `worker`, only on a call that succeeded, is what did the work.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import random
import signal
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from aiohttp import web

import gateway_app
import request_ui

SYSTEM = "You review livestream subtitles. Output only the most likely topic: sports, weather, music or cooking."
SUBTITLES = (
    "With two minutes left, the captain scores the winning goal.",
    "Listen to this new song on my acoustic guitar.",
    "Add the chopped onions and fry them in a tablespoon of butter.",
    "The forecast calls for heavy rain and strong winds tonight.",
    "She clears the last hurdle and wins the race.",
    "The drummer counts in and the band starts the chorus.",
    "Simmer the soup for twenty minutes, then stir in the cream.",
    "Expect snow in the north and clear skies on the coast.",
)
NAMES = ("Livepeer", "Maya", "Alex")
CLIPS = ("sunrise", "orbit", "test-pattern")
CLIP_MS = 8000
ROTA = ("classification", "frame", "hello", "metadata")
APP_OF = {"classification": "chat", "frame": "media", "metadata": "media", "hello": "hello-world"}
WORKER_OF = {"frame": "FFmpeg", "metadata": "FFprobe", "hello": "hello-world"}  # a classification's is the configured model
CALL_TIMEOUT = 60
TEXT_MAX = 300


class BadCall(Exception):
    """A requested call that names no job."""


class Relay(BaseHTTPRequestHandler):
    """Passes a request to the signer and keeps the ticket of each payment."""

    def log_message(self, *_):
        pass

    def forward(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in ("connection", "host", "accept-encoding", "transfer-encoding")}
        signer = HTTPConnection("127.0.0.1", self.server.signer, timeout=30)
        try:
            signer.request(self.command, self.path, body=body, headers=headers)
            answer = signer.getresponse()
            payload = answer.read()
        except (OSError, HTTPException) as error:
            return self.send_error(502, f"the signer did not answer: {type(error).__name__}")
        finally:
            signer.close()
        if answer.status == 200 and b'"payment"' in payload:
            read = subprocess.run([self.server.reader], input=payload, capture_output=True)
            if read.returncode == 0:
                self.server.tickets.append(json.loads(read.stdout))
            else:
                print(read.stderr.decode().strip(), flush=True)
        self.send_response(answer.status)
        self.send_header("Content-Type", answer.getheader("Content-Type", "application/json"))
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = forward


def relay(port: int, signer: int, reader: str) -> list[dict]:
    """A running relay's list of the tickets it has seen."""
    server = ThreadingHTTPServer(("127.0.0.1", port), Relay)
    server.signer, server.reader, server.tickets = signer, reader, []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.tickets


class OnlyNode:
    """Builder Core's selection policy: only the node this call is for."""
    url = ""

    def order(self, candidates, request):
        return [r for r in candidates if r.orchestrator_url == self.url]


class Traffic:
    def __init__(self, config: dict, engine, actor, policy, gateway):
        self.config, self.engine, self.actor, self.policy, self.gateway = config, engine, actor, policy, gateway
        self.activity = Path(config["activity"])
        self.calls = self.counted() if self.activity.is_file() else 0
        self.lock = asyncio.Lock()

    def counted(self) -> int:
        """The calls already spent from this network's budget: every line of
        activity.jsonl but those another payer made, such as a gateway that
        appends its own. A line that cannot be read counts, so no damage to
        the file frees a call the payers were not funded for."""
        ours = {payer.lower() for payer in self.config["payers"].values()}
        spent = 0
        for line in self.activity.read_text().splitlines():
            try:
                payer = json.loads(line)["payer"]
                spent += not isinstance(payer, str) or payer.lower() in ours
            except (ValueError, TypeError, KeyError):
                spent += 1
        return spent

    def node_for(self, app: str) -> dict | None:
        """The joined node that offers the app and that the directory lists
        now, by its published address."""
        listed = {(r.orchestrator_url, r.app) for r in self.engine.discovery.snapshot.runners or ()}
        nodes = json.loads(Path(self.config["nodes"]).read_text())
        offering = [n for n in nodes if n["app"] == app and (n["url"], app) in listed]
        return random.choice(offering) if offering else None

    def offered(self) -> list[str]:
        """The kinds of job a call could buy now. The gateway finds the nodes
        for itself, so a classification needs its view too."""
        kinds = [kind for kind, app in APP_OF.items() if self.node_for(app)]
        if "classification" in kinds and not any(x["app"] == "chat" for x in self.gateway.seen() or ()):
            kinds.remove("classification")
        return kinds

    @staticmethod
    def job(asked: dict) -> tuple[str, str, dict]:
        """(kind, the input as a person reads it, the job's body)."""
        kind = asked.get("kind")
        if kind not in APP_OF:
            raise BadCall("kind is one of " + ", ".join(APP_OF))
        if kind in ("classification", "hello"):
            text = asked.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > TEXT_MAX:
                raise BadCall(f"text is 1 to {TEXT_MAX} characters")
            return kind, text, {"name" if kind == "hello" else "text": text}
        clip, at_ms = asked.get("clip", CLIPS[0]), asked.get("at_ms", 0)
        if clip not in CLIPS or type(at_ms) is not int or not 0 <= at_ms < CLIP_MS:
            raise BadCall(f"clip is one of {', '.join(CLIPS)}, and at_ms is 0 to {CLIP_MS - 1}")
        shown = f"Frame of {clip} at {at_ms / 1000:.2f} s" if kind == "frame" else f"Details of the clip {clip}"
        return kind, shown, {"operation": kind, "clip": clip, "at_ms": at_ms}

    async def classify(self, node: dict, text: str) -> tuple[int, str]:
        headers = {"authorization": f"Bearer {self.gateway.key}", gateway_app.NODE_HEADER: node["url"],
                   gateway_app.CALL_HEADER: uuid.uuid4().hex}
        body = {"model": gateway_app.MODEL, "max_tokens": 8, "temperature": 0,
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}]}
        status, got = await asyncio.to_thread(gateway_app.get, self.gateway.base + "/v1/chat/completions", headers, body,
                                              CALL_TIMEOUT)
        if status == 200:
            return status, (got["choices"][0]["message"]["content"] or "").strip()
        return status or 502, f"error: {json.dumps(got)[:200]}"

    async def ask(self, node: dict, kind: str, body: dict) -> tuple[int, str, str | None]:
        from livepeer_builder import JobRequest
        from livepeer_builder.errors import JobFailed

        self.policy.url = node["url"]
        try:
            reply = await asyncio.wait_for(self.engine.jobs.run(
                self.actor, JobRequest(app=node["app"], path="/hello" if kind == "hello" else "/job", payload=body)), CALL_TIMEOUT)
        except JobFailed as error:
            return getattr(error.job.failure, "status_code", None) or 502, f"error: {str(error)[:200]}", None
        got = json.loads(reply.content)
        if kind == "hello":
            return reply.status_code, got["message"], None
        return reply.status_code, got["result"], got.get("image")

    async def call(self, asked: dict, source: str) -> dict | None:
        """One paid call and its record; None when no node offers it now.
        source is form, script or api: which of them is calling."""
        kind, shown, body = self.job(asked)
        async with self.lock:
            if self.calls >= self.config["max_calls"]:
                raise BadCall("this network's budget of calls is spent; start it again for a new one")
            node = self.node_for(APP_OF[kind])
            if node is None:
                return None
            app = "Subtitles" if kind == "classification" else "Clips"
            tickets = self.config["tickets"][app]
            before, image = len(tickets), None
            began = time.monotonic()
            try:
                if kind == "classification":
                    via, worker = "Inference Gateway", self.config["model"]
                    status, output = await self.classify(node, body["text"])
                else:
                    via, worker = "Builder Core", WORKER_OF[kind]
                    status, output, image = await self.ask(node, kind, body)
            except (asyncio.TimeoutError, TimeoutError):
                status, output = 504, f"error: no answer within {CALL_TIMEOUT} s"
            except Exception as error:  # every failure of a real call is recorded as one
                status, output = 502, f"error: {type(error).__name__}: {str(error)[:200]}"
            latency = round((time.monotonic() - began) * 1000)
            new = tickets[before:]
            if len(new) > 1 or any(t["recipient"].lower() != node["node"].lower() for t in new):
                print(f"unexpected tickets in one {kind} call: {new}", flush=True)
                new = []
            record = {"id": uuid.uuid4().hex, "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "kind": kind, "input": shown, "output": output, "node": node["node"],
                      "payer": self.config["payers"][app], "ticket": new[0]["hash"] if new else "",
                      "latency_ms": latency, "status": status, "source": source, "via": via}
            if 200 <= status < 300:
                record["worker"] = worker
            if image:
                record["image"] = image
            with open(self.activity, "ab", buffering=0) as out:  # one write, so a line never interleaves with another writer's
                out.write((json.dumps(record) + "\n").encode())
            self.calls += 1
            print(f"{record['at']} {kind} at {node['name']}: {status} in {latency} ms, ticket {record['ticket'][:12] or 'none'}",
                  flush=True)
            return record

    async def keep_going(self) -> None:
        """The rota's next call every so often, until the budget is spent. A
        call no node offers now is skipped, not recorded."""
        turn = 0
        while self.calls < self.config["max_calls"]:
            kind = ROTA[turn % len(ROTA)]
            asked = {"kind": kind, "clip": random.choice(CLIPS), "at_ms": random.randrange(0, CLIP_MS, 250)}
            asked["text"] = SUBTITLES[turn // len(ROTA) % len(SUBTITLES)] if kind == "classification" else random.choice(NAMES)
            turn += 1
            try:
                done = await self.call(asked, "script")
            except BadCall:
                break
            await asyncio.sleep(self.config["every_s"] if done else 1)
        print(f"the budget of {self.config['max_calls']} calls is spent: no more are sent", flush=True)

    async def status(self, _request) -> web.Response:
        return web.json_response({"calls": self.calls, "max_calls": self.config["max_calls"],
                                  "every_s": self.config["every_s"], "offered": await asyncio.to_thread(self.offered)})

    async def requested(self, request) -> web.Response:
        try:
            asked = await request.json()
            record = await self.call(asked if isinstance(asked, dict) else {}, "api")
        except ValueError:
            return web.json_response({"error": "the body must be JSON"}, status=400)
        except BadCall as error:
            return web.json_response({"error": str(error)}, status=400)
        if record is None:
            return web.json_response({"error": "no node offers this job now"}, status=503)
        return web.json_response(record)


def service(traffic: Traffic) -> web.Application:
    app = web.Application(client_max_size=16 << 10)
    app.add_routes([web.get("/status", traffic.status), web.post("/call", traffic.requested)])
    request_ui.install(app, traffic)
    return app


async def main(config: dict) -> None:
    from livepeer_builder import ActorContext, BuilderEngine, EngineSettings
    from livepeer_builder.runtime.assembly import EngineSupply

    stopped = asyncio.Event()
    for one in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(one, stopped.set)
    config["tickets"] = {app: relay(config["relays"][app], config["signers"][app], config["reader"])
                         for app in config["payers"]}
    gateway_app.MODEL = config["model"]
    run = Path(config["run"]) / f"apps-{int(time.time())}"  # each start has its own databases
    (run / "logs").mkdir(parents=True)
    gateway = gateway_app.GatewayApp("subtitles", "chat", config["gateway_port"], Path(config["gateway_python"]), run)
    procs: dict = {}
    policy = OnlyNode()
    settings = EngineSettings(database_url=f"sqlite+aiosqlite:///{run / 'builder.db'}", discovery_url=config["directory"],
                              signer_url=f"http://127.0.0.1:{config['relays']['Clips']}", max_paid_attempts=1,
                              discovery_interval_s=2, cost_sync_interval_s=3600)
    supply = EngineSupply(selection=policy, credentials=gateway_app.LocalCredentials(), usage_source=None)
    actor = ActorContext(actor_id="clips", permissions=frozenset({"discover", "jobs.run", "jobs.read", "costs.read"}))
    try:
        await asyncio.to_thread(gateway.start, procs, gateway.environment(
            f"http://127.0.0.1:{config['relays']['Subtitles']}", config["directory"]))
        async with await BuilderEngine.create(settings, supply=supply) as engine:
            traffic = Traffic(config, engine, actor, policy, gateway)
            runner = web.AppRunner(service(traffic), access_log=None)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", config["port"]).start()
            print("ready", flush=True)
            sending = [] if config["every_s"] is None else [asyncio.create_task(traffic.keep_going())]
            await stopped.wait()
            for task in sending:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await runner.cleanup()
    finally:
        for process in procs.values():
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)


if __name__ == "__main__":
    asyncio.run(main(json.loads(Path(sys.argv[1]).read_text())))
