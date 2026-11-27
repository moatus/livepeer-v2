"""Run the runner examples' hello-world app, unchanged, on a loopback port,
as one offer, with the GET /health a node checks. With hold_ms, each job is
held that many milliseconds before the example answers it, so a node's
capacity can bind.
A job whose JSON body says "fail": true is answered 500 with the
launcher's own error before it reaches the example: the simulator's own
failure of a node that serves badly, sent by the run for the jobs its
draws fail.

    python hello.py <runner.py> <port> <hold_ms> <node url> <secret file> <app> <price USD> <capacity>

The example keeps its own registration, by heartbeat through the pinned
gateway SDK's register_runner, at startup, and its unregistration at
cleanup, which SIGINT runs. The launcher gives register_runner the offer's
app (the capability), its price in USD and its capacity, and the
node's bootstrap secret read from the file, in place of the example's own
app id, default capacity and the secret on its command line. No upstream
file is changed.
"""
import asyncio
import runpy
import sys
from pathlib import Path

from aiohttp import web

import livepeer_gateway.live_runner as live_runner

source, port, hold_ms, node, secret_file, app, price, capacity = sys.argv[1:]
hold_ms = int(hold_ms)
secret = Path(secret_file).read_text().strip()
sys.argv = [source, "--runner-url", f"http://127.0.0.1:{port}", "--orchestrator", node,
            "--orchSecret", "given-by-the-launcher", "--price", price]
register = live_runner.register_runner


async def register_offer(*args, **kwargs):
    # The offer's terms: its capability as the app id, its price, its capacity. A float's
    # JSON is its shortest exact form, so 0.099999 is sent as 0.099999.
    kwargs.update(app=app, price=float(price), capacity=int(capacity), secret=secret)
    return await register(*args, **kwargs)


live_runner.register_runner = register_offer
serve = web.run_app
FAILED = "failed by the simulator after the node received the payment"


async def health(_):
    return web.Response()


@web.middleware
async def hold(request, handler):
    if request.path != "/health":
        await asyncio.sleep(hold_ms / 1000)
    return await handler(request)


@web.middleware
async def failing(request, handler):
    if request.method == "POST" and request.can_read_body:
        try:
            body = await request.json()  # aiohttp keeps the body, so the example reads it again
        except ValueError:
            body = None
        if isinstance(body, dict) and body.get("fail") is True:
            # The node calls the runner only after it received and charged the payment.
            return web.json_response({"error": FAILED}, status=500)
    return await handler(request)


def run_app(app, **kwargs):
    app.router.add_get("/health", health)
    if hold_ms:
        app.middlewares.append(hold)
    app.middlewares.append(failing)
    return serve(app, **{**kwargs, "port": int(port)})


web.run_app = run_app
runpy.run_path(source, run_name="__main__")
