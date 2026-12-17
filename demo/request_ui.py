"""A one-form page on the demo traffic service: a presenter asks for one job
and lands on its record in the read-only explorer.

    request_ui.install(app, traffic)

It adds GET / and POST /send to the app network_traffic.py serves. A sent form
is one traffic.call, under the same lock, limits and budget as POST /call. The
page is request.html, a string.Template.

install() also guards every route of the app, POST /call included: only a
loopback Host is answered, and a browser may POST only from this page. A
program that sends no Origin, such as demo/network, is not affected.
"""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path
from string import Template
from urllib.parse import quote

from aiohttp import web

PAGE = Path(__file__).with_name("request.html")
EXPLORER = "http://127.0.0.1:18787"  # the one request.html links; a service may name another port
KIND = "classification"
AT_MS = "4000"
LOOPBACK = re.compile(r"(127\.0\.0\.1|localhost)(:\d{1,5})?")
# The referrer policy keeps a real Origin on the form's POST.
HEADERS = {
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


@web.middleware
async def local_only(request: web.Request, handler):
    if not LOOPBACK.fullmatch(request.host):
        return web.json_response({"error": "this service answers only on loopback"}, status=403)
    if request.method == "POST":
        origin, site = request.headers.get("Origin"), request.headers.get("Sec-Fetch-Site")
        if origin not in (None, f"http://{request.host}") or site not in (None, "same-origin", "none"):
            return web.json_response({"error": "send this from the demo's own page"}, status=403)
    return await handler(request)


def install(app: web.Application, traffic) -> None:
    # The service runs as __main__, so importing it by name would make a
    # second copy, whose BadCall is not the one traffic.call raises.
    service = sys.modules[type(traffic).__module__]
    port = traffic.config.get("explorer_port")
    explorer = f"http://127.0.0.1:{port}" if port else EXPLORER
    # form-action names the explorer too: browsers hold a form's redirect to it.
    headers = HEADERS | {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                                                    f"frame-ancestors 'none'; form-action 'self' {explorer}"}

    def page(kind: str, text: str | None = None, error: str = "", status: int = 200) -> web.Response:
        if kind not in service.APP_OF:
            kind = KIND
        if text is None:
            text = service.NAMES[0] if kind == "hello" else service.SUBTITLES[0]
        values = {"kind": kind, "error": error, "text": text,
                  "calls": traffic.calls, "budget": traffic.config["max_calls"]}
        # Replaced, not a name in the page: a running service reads the page again at each request,
        # and one started before would not know the name.
        template = PAGE.read_text(encoding="utf-8").replace(EXPLORER, explorer)
        body = Template(template).substitute({k: html.escape(str(v)) for k, v in values.items()})
        return web.Response(text=body, status=status, content_type="text/html", headers=headers)

    async def show(request: web.Request) -> web.Response:
        return page(request.query.get("kind", KIND))

    async def send(request: web.Request) -> web.Response:
        if request.content_type != "application/x-www-form-urlencoded":
            return page(KIND, error="Send this job with the form below.", status=400)
        try:
            form = await request.post()
        except web.HTTPRequestEntityTooLarge:
            return page(KIND, error=f"Text is 1 to {service.TEXT_MAX} characters.", status=413)
        except (ValueError, LookupError):  # not text in the charset it names
            return page(KIND, error="The form could not be read. Try again.", status=400)
        kind, text = form.get("kind", ""), None
        asked: dict = {"kind": kind}
        if kind in ("classification", "hello"):
            # A form sends a line break as two characters; the box counts one.
            text = asked["text"] = form.get("text", "").replace("\r\n", "\n")
        elif kind in ("frame", "metadata"):
            asked["clip"] = form.get("clip", "")
            if kind == "frame":
                at_ms = form.get("at_ms", AT_MS)
                asked["at_ms"] = int(at_ms) if re.fullmatch(r"[0-9]{1,4}", at_ms) else None
        try:
            traffic.job(asked)
        except service.BadCall as error:
            return page(kind, text, f"Check the form: {error}.", 400)
        try:
            record = await traffic.call(asked, "form")
        except service.BadCall:  # the job is sound, so the budget is what is left to refuse it
            return page(kind, text, "This network's budget of calls is spent. Start the network again for a new one.", 409)
        except Exception as error:
            print(f"the request page's {kind} call failed: {type(error).__name__}: {error}", flush=True)
            return page(kind, text, "Something went wrong. Look for the job in the explorer before you send it again.", 500)
        if record is None:
            return page(kind, text, "No node offers this job right now. Nothing was sent. Try again in a moment.", 503)
        return web.Response(status=303, headers={
            "Location": f"{explorer}/activity?id={quote(record['id'], safe='')}", "Cache-Control": "no-store"})

    app.middlewares.append(local_only)
    app.add_routes([web.get("/", show), web.post("/send", send)])
