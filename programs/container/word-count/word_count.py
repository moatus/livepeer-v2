"""word-count: a small example runner for an operator's own app.

    python3 -I word_count.py        (listens on WORD_COUNT_LISTEN, 127.0.0.1:19120)

It runs as a sidecar sharing the node container's network, on loopback
only, where the node's runner entry for app "word-count" points:

    GET  /health                    200 {"ok":true}
    POST /   {"text":"Livepeer works now"}   200 {"words":3,"characters":18}

A body is one JSON object holding a "text" string and nothing else, at
most 4096 bytes. Anything else is refused with a fixed message. It keeps
nothing, holds no key, and logs no request: no body, path or header.
"""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address

MAX_BODY = 4096


class Refused(ValueError):
    pass


def no_duplicates(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise Refused("a key appears twice")
        out[k] = v
    return out


def no_constant(name):
    raise Refused("not a JSON number")


def count(body: bytes) -> dict:
    try:
        req = json.loads(body.decode("utf-8"), object_pairs_hook=no_duplicates, parse_constant=no_constant)
    except Refused:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Refused("the body is not JSON") from None
    if not isinstance(req, dict) or set(req) != {"text"} or not isinstance(req["text"], str):
        raise Refused('the body must be {"text": "<string>"}')
    text = req["text"]
    return {"words": len(text.split()), "characters": len(text)}


class Handler(BaseHTTPRequestHandler):
    server_version = "word-count"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 15

    def log_message(self, *args):  # no request is logged
        pass

    def answer(self, status: int, obj: dict) -> None:
        data = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            self.answer(200, {"ok": True})
        else:
            self.answer(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/":
            self.close_connection = True
            return self.answer(404, {"error": "not found"})
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            return self.answer(411, {"error": "a Content-Length is required"})
        if int(length) > MAX_BODY:
            self.close_connection = True
            return self.answer(413, {"error": f"the body is larger than {MAX_BODY} bytes"})
        try:
            self.answer(200, count(self.rfile.read(int(length))))
        except Refused as e:
            self.answer(400, {"error": str(e)})


def listen_address(raw: str) -> tuple[str, int]:
    host, _, port = raw.rpartition(":")
    try:
        if not ip_address(host).is_loopback or not port.isdigit() or not 1 <= int(port) <= 65535:
            raise ValueError
    except ValueError:
        sys.exit(f"word-count: WORD_COUNT_LISTEN {raw!r} is not a loopback IPv4 address and port")
    return host, int(port)


def main() -> None:
    raw = os.environ.get("WORD_COUNT_LISTEN", "127.0.0.1:19120")
    addr = listen_address(raw)
    server = ThreadingHTTPServer(addr, Handler)
    server.daemon_threads = True
    print(f"word-count: serving on {raw}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
