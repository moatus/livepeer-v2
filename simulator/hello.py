"""Run the runner examples' hello-world app, unchanged, on a loopback port,
with the GET /health a node checks. With hold_ms, each job is held that many
milliseconds before the example answers it, so a node's capacity can bind.

    python hello.py <runner.py> <port> [hold_ms]
    python hello.py <runner.py> <port> <hold_ms> <node url> <secret file> <app> <price USD> <capacity>

The first form is a static runner: a node's runner file lists it, so the
example's own registration with an orchestrator is left out. The second is
an offer: the example keeps its own registration, by heartbeat through the
pinned gateway SDK's register_runner, at startup, and its unregistration at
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

source, port, *rest = sys.argv[1:]
hold_ms = int(rest[0]) if rest else 0
offer = rest[1:]
sys.argv = [source, "--runner-url", f"http://127.0.0.1:{port}"]
if offer:
    import livepeer_gateway.live_runner as live_runner

    node, secret_file, app, price, capacity = offer
    secret = Path(secret_file).read_text().strip()
    sys.argv += ["--orchestrator", node, "--orchSecret", "given-by-the-launcher", "--price", price]
    register = live_runner.register_runner

    async def register_offer(*args, **kwargs):
        # The offer's terms: its capability as the app id, its price, its capacity. A float's
        # JSON is its shortest exact form, so 0.099999 is sent as 0.099999.
        kwargs.update(app=app, price=float(price), capacity=int(capacity), secret=secret)
        return await register(*args, **kwargs)
    live_runner.register_runner = register_offer
serve = web.run_app


async def health(_):
    return web.Response()


@web.middleware
async def hold(request, handler):
    if request.path != "/health":
        await asyncio.sleep(hold_ms / 1000)
    return await handler(request)


def run_app(app, **kwargs):
    app.router.add_get("/health", health)
    if hold_ms:
        app.middlewares.append(hold)
    if not offer:
        # A static runner neither registers with an orchestrator at startup nor leaves at cleanup.
        app.on_startup[:] = [h for h in app.on_startup if getattr(h, "__name__", "") != "_on_startup"]
        app.on_cleanup[:] = [h for h in app.on_cleanup if getattr(h, "__name__", "") != "_on_cleanup"]
    return serve(app, **{**kwargs, "port": int(port)})


web.run_app = run_app
runpy.run_path(source, run_name="__main__")
