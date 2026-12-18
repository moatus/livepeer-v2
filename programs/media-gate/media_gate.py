#!/usr/bin/env python3
"""The media gate: the one door from a node to a private GPU media worker.

    python3 media_gate.py --upstream http://10.0.0.5:19191/ --secret-file FILE --state DIR

It listens on loopback only (127.0.0.1:19090 unless told otherwise), inside
the node container's network namespace, where the node's runner
configuration points. The node takes the payment and passes the request
body on unchanged; the gate then checks, on its own, that the request was
signed by the gateway that holds the shared secret, and only then asks the
GPU worker for one job. Test USDC proves nothing here: anyone can mint it.

    POST <any path> <- {"kind": "frame" | "metadata",
                        "clip": "test-pattern" | "sunrise" | "orbit",
                        "at_ms": 0..7999,          (0 when left out)
                        "_auth": {"ts": <unix seconds>, "nonce": <32 hex>,
                                  "mac": <64 hex>}}
    GET  /health    -> 200 while the worker answers its health and this
                       hour's budget is not spent, else 503

    mac = HMAC-SHA256(secret, "lp2-media:v1:<ts>:<nonce>:<kind>:<clip>:<at_ms>")

The secret file holds 64 lowercase hex characters, decoded to 32 bytes. A
request is refused before the GPU is touched when it is malformed or has a
field not listed above (400), is too large (413), carries a proof that does
not match or is more than 60 seconds from now (401), reuses a nonce (409),
finds this hour's budget spent (429) or finds a job already running (503).
Nonces and the hour's jobs are kept in SQLite under --state, so a restart
forgets neither.

The worker is sent only {"kind", "clip", "at_ms"}: no proof, header, path
or anything else the caller sent. Its answer must have the shape of
demo/media_runner.py's, and a frame must name "encoder": "h264_nvenc";
anything else, a redirect, an answer too large or one later than the job's
time limit is refused (502, 504). The log names events and statuses only,
never a body, header, path, nonce or the secret.
"""
import argparse
import base64
import binascii
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import signal
import socket
import sqlite3
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KINDS = ("frame", "metadata")
CLIPS = ("test-pattern", "sunrise", "orbit")
DURATION_MS = 8000
FIELDS = {"kind", "clip", "at_ms", "_auth"}
AUTH_FIELDS = {"ts", "nonce", "mac"}
NONCE = re.compile(r"[0-9a-f]{32}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
MAX_SKEW = 60          # seconds a proof's ts may be from the gate's clock
HOUR = 3600
BODY_MAX = 4096        # bytes of a request
REPLY_MAX = 256 * 1024  # bytes of the worker's answer
JPEG_MAX = 48 * 1024   # bytes of the decoded frame
SOCKET_TIMEOUT = 10    # seconds to wait on a silent caller
HEALTH_TIMEOUT = 3     # seconds the worker's health may take


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def load_secret(path):
    try:
        with open(path, "rb") as f:
            text = f.read(200).strip().decode("ascii")
    except (OSError, UnicodeDecodeError):
        raise SystemExit("media-gate: the secret file cannot be read")
    if not HEX64.match(text):
        raise SystemExit("media-gate: the secret file must hold 64 lowercase hex characters")
    return bytes.fromhex(text)


def sign(secret, ts, nonce, kind, clip, at_ms):
    message = f"lp2-media:v1:{ts}:{nonce}:{kind}:{clip}:{at_ms}".encode()
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def unique_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def no_constant(name):
    raise ValueError(name)


def parse(body):
    """(kind, clip, at_ms, ts, nonce, mac) from a request body, or Refused."""
    try:
        job = json.loads(body.decode("utf-8"), object_pairs_hook=unique_keys, parse_constant=no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Refused(400, "the body must be one JSON object") from None
    if not isinstance(job, dict) or not FIELDS - {"at_ms"} <= set(job) <= FIELDS:
        raise Refused(400, "the body must have kind, clip, _auth and optionally at_ms, and nothing else")
    kind, clip, at_ms, auth = job["kind"], job["clip"], job.get("at_ms", 0), job["_auth"]
    if not isinstance(kind, str) or kind not in KINDS:
        raise Refused(400, "kind must be frame or metadata")
    if not isinstance(clip, str) or clip not in CLIPS:
        raise Refused(400, "clip must be one of " + ", ".join(CLIPS))
    if type(at_ms) is not int or not 0 <= at_ms < DURATION_MS:
        raise Refused(400, f"at_ms must be an integer from 0 to {DURATION_MS - 1}")
    if not isinstance(auth, dict) or set(auth) != AUTH_FIELDS:
        raise Refused(400, "_auth must have ts, nonce and mac, and nothing else")
    ts, nonce, mac = auth["ts"], auth["nonce"], auth["mac"]
    if type(ts) is not int or not 0 < ts < 2 ** 40:
        raise Refused(400, "_auth.ts must be an integer of Unix seconds")
    if not isinstance(nonce, str) or not NONCE.match(nonce):
        raise Refused(400, "_auth.nonce must be 32 lowercase hex characters")
    if not isinstance(mac, str) or not HEX64.match(mac):
        raise Refused(400, "_auth.mac must be 64 lowercase hex characters")
    return kind, clip, at_ms, ts, nonce, mac


class Store:
    """The nonces seen and the jobs started in the last hour, on disk."""

    def __init__(self, folder):
        os.makedirs(folder, mode=0o700, exist_ok=True)
        path = os.path.join(folder, "media-gate.sqlite")
        old = os.umask(0o077)
        try:
            self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=5)
        finally:
            os.umask(old)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS nonce (nonce TEXT PRIMARY KEY, ts INTEGER NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS job (at REAL NOT NULL)")
        self.lock = threading.Lock()

    def started_this_hour(self, now):
        with self.lock:
            return self.db.execute("SELECT count(*) FROM job WHERE at > ?", (now - HOUR,)).fetchone()[0]

    def admit(self, nonce, ts, now, per_hour):
        """Spend the nonce, and start a job if the hour allows one. Returns
        None, "replay" or "hour"."""
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                # A proof older than MAX_SKEW is refused before this, so a
                # nonce whose ts is older than that can never come back.
                self.db.execute("DELETE FROM nonce WHERE ts < ?", (now - 2 * MAX_SKEW,))
                self.db.execute("DELETE FROM job WHERE at <= ?", (now - HOUR,))
                if self.db.execute("SELECT 1 FROM nonce WHERE nonce = ?", (nonce,)).fetchone():
                    self.db.execute("ROLLBACK")
                    return "replay"
                self.db.execute("INSERT INTO nonce VALUES (?, ?)", (nonce, ts))
                if self.db.execute("SELECT count(*) FROM job").fetchone()[0] >= per_hour:
                    self.db.execute("COMMIT")
                    return "hour"
                self.db.execute("INSERT INTO job VALUES (?)", (now,))
                self.db.execute("COMMIT")
                return None
            except BaseException:
                self.db.execute("ROLLBACK")
                raise


class Worker:
    """The private GPU worker, at the one address the operator gave."""

    def __init__(self, url, timeout):
        u = urllib.parse.urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password \
                or u.query or u.fragment:
            raise SystemExit("media-gate: --upstream must be an http or https URL with no user, query or fragment")
        self.https, self.host, self.timeout = u.scheme == "https", u.hostname, timeout
        self.port = u.port or (443 if self.https else 80)
        self.path = u.path or "/"

    def call(self, method, path, body, timeout):
        """(status, body) with at most REPLY_MAX + 1 bytes read, the whole
        exchange limited to `timeout` seconds. Redirects are not followed."""
        cls = http.client.HTTPSConnection if self.https else http.client.HTTPConnection
        conn = cls(self.host, self.port, timeout=timeout)
        expired, sockets = threading.Event(), []

        def expire():
            # The response keeps reading from the socket after the
            # connection lets go of it, so the socket itself is closed.
            expired.set()
            for sock in sockets:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        timer = threading.Timer(timeout, expire)
        timer.start()
        try:
            headers = {"Accept": "application/json"}
            if body is not None:
                headers["Content-Type"] = "application/json"
            conn.connect()
            sockets.append(conn.sock)
            if expired.is_set():
                raise TimeoutError
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            data = response.read(REPLY_MAX + 1)
            if expired.is_set():
                raise TimeoutError
            return response.status, data
        except (TimeoutError, socket.timeout):
            raise Refused(504, "the GPU worker ran out of time") from None
        except (OSError, http.client.HTTPException):
            if expired.is_set():
                raise Refused(504, "the GPU worker ran out of time") from None
            raise Refused(502, "the GPU worker could not be reached") from None
        finally:
            timer.cancel()
            conn.close()

    def healthy(self):
        try:
            status, _ = self.call("GET", "/health", None, HEALTH_TIMEOUT)
        except Refused:
            return False
        return status == 200

    def job(self, kind, clip, at_ms):
        body = json.dumps({"kind": kind, "clip": clip, "at_ms": at_ms}).encode()
        status, data = self.call("POST", self.path, body, self.timeout)
        if status == 503:
            raise Refused(503, "the GPU worker is busy, try again")
        if status != 200:
            raise Refused(502, f"the GPU worker answered HTTP {status}")
        if len(data) > REPLY_MAX:
            raise Refused(502, "the GPU worker's answer was too large")
        return checked(kind, data)


def checked(kind, data):
    """The worker's answer, rebuilt from the fields it must have."""
    try:
        reply = json.loads(data.decode("utf-8"), parse_constant=no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        reply = None
    if not isinstance(reply, dict):
        raise Refused(502, "the GPU worker's answer was not a JSON object")
    result, width, height, duration = (reply.get(k) for k in ("result", "width", "height", "duration_ms"))
    encoder, image = reply.get("encoder"), reply.get("image")
    ok = isinstance(result, str) and 0 < len(result) <= 500 \
        and all(type(v) is int and 0 < v <= 8192 for v in (width, height)) \
        and type(duration) is int and 0 < duration <= 60000
    if kind == "frame":
        ok = ok and encoder == "h264_nvenc" and isinstance(image, str) and len(image) <= 4 * JPEG_MAX // 3 + 4
        if ok:
            try:
                jpeg = base64.b64decode(image, validate=True)
            except (binascii.Error, ValueError):
                jpeg = b""
            ok = 0 < len(jpeg) <= JPEG_MAX and jpeg.startswith(b"\xff\xd8\xff") and jpeg.endswith(b"\xff\xd9")
    else:
        ok = ok and image is None and encoder in (None, "h264_nvenc")
    if not ok:
        raise Refused(502, "the GPU worker's answer did not have the expected shape")
    out = {"result": result, "width": width, "height": height, "duration_ms": duration}
    if image is not None:
        out["image"] = image
    if encoder is not None:
        out["encoder"] = encoder
    return out


def log(event, **fields):
    extra = "".join(f" {k}={v}" for k, v in fields.items())
    print(f"media-gate: {event}{extra}", file=sys.stderr, flush=True)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = SOCKET_TIMEOUT
    secret = store = worker = None
    per_hour = 60
    busy = threading.Lock()

    def log_message(self, *args):
        # The default line holds the request path; nothing a caller sent is logged.
        pass

    def reply(self, status, value):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_GET(self):
        if self.path != "/health":
            return self.reply(404, {"error": "GET /health, or POST a job"})
        left = self.per_hour - self.store.started_this_hour(time.time())
        if left <= 0:
            return self.reply(503, {"status": "unavailable", "reason": "this hour's jobs are spent"})
        if not self.worker.healthy():
            return self.reply(503, {"status": "unavailable", "reason": "the GPU worker is not healthy"})
        self.reply(200, {"status": "ok", "kinds": list(KINDS), "clips": list(CLIPS),
                         "duration_ms": DURATION_MS, "jobs_left_this_hour": left})

    def do_POST(self):
        start = time.monotonic()
        fields = {}
        try:
            value, status = self.job(fields), 200
        except Refused as e:
            value, status = {"error": str(e)}, e.status
        log("job" if status == 200 else "refused", status=status, **fields,
            ms=round((time.monotonic() - start) * 1000))
        self.reply(status, value)

    def body(self):
        length, chunked = self.headers.get("Content-Length"), self.headers.get("Transfer-Encoding")
        if chunked is not None:
            if length is not None or chunked.strip().lower() != "chunked":
                raise Refused(400, "send one Content-Length or chunked")
            return self.chunks()
        if length is None or not (length.isascii() and length.isdigit()):
            raise Refused(400, "a Content-Length is required")
        if len(length) > 9 or int(length) > BODY_MAX:
            raise Refused(413, f"the body may be at most {BODY_MAX} bytes")
        data = self.rfile.read(int(length))
        if len(data) != int(length):
            raise Refused(400, "the body ended early")
        return data

    def chunks(self):
        data = bytearray()
        while True:
            line = self.rfile.readline(64)
            size = line[:-2].split(b";")[0].strip()
            if not line.endswith(b"\r\n") or not 0 < len(size) <= 8 \
                    or not all(c in b"0123456789abcdefABCDEF" for c in size):
                raise Refused(400, "a chunk was malformed")
            size = int(size, 16)
            if size == 0:
                for _ in range(16):
                    if self.rfile.readline(1024) == b"\r\n":
                        return bytes(data)
                raise Refused(400, "a chunk was malformed")
            if len(data) + size > BODY_MAX:
                raise Refused(413, f"the body may be at most {BODY_MAX} bytes")
            piece = self.rfile.read(size)
            data += piece
            if len(piece) != size or self.rfile.read(2) != b"\r\n":
                raise Refused(400, "a chunk was malformed")

    def job(self, fields):
        kind, clip, at_ms, ts, nonce, mac = parse(self.body())
        fields.update(kind=kind, clip=clip)
        if not hmac.compare_digest(sign(self.secret, ts, nonce, kind, clip, at_ms), mac):
            raise Refused(401, "the proof does not match")
        now = time.time()
        if abs(now - ts) > MAX_SKEW:
            raise Refused(401, "the proof is stale")
        if not self.busy.acquire(blocking=False):
            raise Refused(503, "a job is already running, try again")
        try:
            refused = self.store.admit(nonce, ts, now, self.per_hour)
            if refused == "replay":
                raise Refused(409, "this proof was already used")
            if refused == "hour":
                raise Refused(429, f"the gate runs at most {self.per_hour} jobs an hour")
            return self.worker.job(kind, clip, at_ms)
        finally:
            self.busy.release()


def loopback(address):
    host, _, port = address.rpartition(":")
    try:
        if ipaddress.ip_address(host.strip("[]")).is_loopback and 0 < int(port) < 65536:
            return host.strip("[]"), int(port)
    except ValueError:
        pass
    raise SystemExit("media-gate: --listen must be a loopback address and port, such as 127.0.0.1:19090")


def main():
    env = os.environ.get
    parser = argparse.ArgumentParser(description="Authorize paid media jobs before a private GPU worker sees them.")
    parser.add_argument("--listen", default=env("LP2_MEDIA_LISTEN", "127.0.0.1:19090"),
                        help="loopback address and port (default 127.0.0.1:19090)")
    parser.add_argument("--upstream", default=env("LP2_MEDIA_UPSTREAM"),
                        help="the private GPU worker's URL; jobs are POSTed to its path, health is GET /health")
    parser.add_argument("--secret-file", default=env("LP2_MEDIA_SECRET_FILE"),
                        help="file holding the shared secret as 64 lowercase hex characters")
    parser.add_argument("--state", default=env("LP2_MEDIA_STATE"), help="folder for the nonces and the hour's jobs")
    parser.add_argument("--per-hour", type=int, default=60, help="jobs in any rolling hour (default 60)")
    parser.add_argument("--job-timeout", type=float, default=30, help="seconds one job may take (default 30)")
    args = parser.parse_args()
    if not (args.upstream and args.secret_file and args.state):
        raise SystemExit("media-gate: --upstream, --secret-file and --state are required")
    if args.per_hour < 1 or not 0 < args.job_timeout <= 120:
        raise SystemExit("media-gate: --per-hour must be at least 1 and --job-timeout from 0 to 120")
    address = loopback(args.listen)
    Handler.secret = load_secret(args.secret_file)
    Handler.worker = Worker(args.upstream, args.job_timeout)
    Handler.store = Store(args.state)
    Handler.per_hour = args.per_hour
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    ThreadingHTTPServer.address_family = socket.AF_INET6 if ":" in address[0] else socket.AF_INET
    with ThreadingHTTPServer(address, Handler) as server:
        server.daemon_threads = True
        log("ready", listen=f"{address[0]}:{server.server_address[1]}", per_hour=args.per_hour)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
