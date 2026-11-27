"""Run the runner examples' hello-world app, unchanged, as a static runner:
on a loopback port, with the GET /health the node's runner file checks,
and without its own registration with an orchestrator, since each node's
runner file lists it. With hold_ms, each job is held that many milliseconds
before the example answers it, so a node's capacity can bind.

    python hello.py <runner.py> <port> [hold_ms]
"""
import asyncio
import runpy
import sys

from aiohttp import web

source, port, *rest = sys.argv[1:]
hold_ms = int(rest[0]) if rest else 0
sys.argv = [source, "--runner-url", f"http://127.0.0.1:{port}"]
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
    # The example registers with an orchestrator at startup and leaves at
    # cleanup; a static runner does neither.
    app.on_startup[:] = [h for h in app.on_startup if getattr(h, "__name__", "") != "_on_startup"]
    app.on_cleanup[:] = [h for h in app.on_cleanup if getattr(h, "__name__", "") != "_on_cleanup"]
    return serve(app, **{**kwargs, "port": int(port)})


web.run_app = run_app
runpy.run_path(source, run_name="__main__")
