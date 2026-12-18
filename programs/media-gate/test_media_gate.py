"""The media gate, run as its own process against a stand-in GPU worker.

    python3 -m unittest test_media_gate          (from this folder)

Ports 36200-36299 on 127.0.0.1. With LP2_NODE_BIN naming the pinned node's
livepeer-orchestrator, one more test sends signed jobs through the real
node, offchain and unpaid, to show the body reaches the gate unchanged.
"""
import base64
import hashlib
import hmac
import http.client
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
GATE_PORT, WORKER_PORT, ELSEWHERE_PORT, NODE_PORT, NODE_METRICS = 36220, 36230, 36231, 36201, 36202
SECRET = "5f" * 32
TINY_JPEG = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffd9")


def proof(kind="frame", clip="orbit", at_ms=1000, ts=None, nonce=None, secret=SECRET, with_at_ms=True):
    ts = int(time.time()) if ts is None else ts
    nonce = nonce or secrets.token_hex(16)
    message = f"lp2-media:v1:{ts}:{nonce}:{kind}:{clip}:{at_ms}".encode()
    mac = hmac.new(bytes.fromhex(secret), message, hashlib.sha256).hexdigest()
    body = {"kind": kind, "clip": clip, "_auth": {"ts": ts, "nonce": nonce, "mac": mac}}
    if with_at_ms:
        body["at_ms"] = at_ms
    return body


def jpeg():
    """A real JPEG from ffmpeg when it is installed, else a minimal one."""
    if not shutil.which("ffmpeg"):
        return TINY_JPEG
    done = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc=size=384x216:rate=1",
                           "-frames:v", "1", "-c:v", "mjpeg", "-f", "image2pipe", "-"],
                          capture_output=True, timeout=20, check=True)
    return done.stdout


class Worker(BaseHTTPRequestHandler):
    """The stand-in GPU worker. `mode` says how it answers a job."""
    mode, delay, seen, image = "ok", 0, [], TINY_JPEG

    def log_message(self, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the gate hung up on a slow answer, as it should

    def send(self, status, body, headers=()):
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.send(200 if self.mode != "unhealthy" else 500, b'{"status":"ok"}')

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        Worker.seen.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(body)})
        job = json.loads(body)
        time.sleep(self.delay)
        reply = {"result": "a frame", "width": 384, "height": 216, "duration_ms": 8000}
        if job["kind"] == "frame":
            reply.update(image=base64.b64encode(self.image).decode(), encoder="h264_nvenc")
        if self.mode == "no-encoder":
            reply.pop("encoder", None)
        elif self.mode == "not-jpeg":
            reply["image"] = base64.b64encode(b"<html>").decode()
        elif self.mode == "huge":
            reply["result"] = "x" * 300_000
        elif self.mode == "redirect":
            return self.send(302, b"", [("Location", f"http://127.0.0.1:{ELSEWHERE_PORT}/")])
        elif self.mode == "busy":
            return self.send(503, b'{"error":"busy"}')
        elif self.mode == "trickle":
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            for b in data:
                self.wfile.write(bytes([b]))
                self.wfile.flush()
                time.sleep(0.05)
            return
        self.send(200, json.dumps(reply).encode())


class Elsewhere(BaseHTTPRequestHandler):
    hits = 0

    def log_message(self, *args):
        pass

    def do_POST(self):
        Elsewhere.hits += 1
        self.send_response(200)
        self.end_headers()

    do_GET = do_POST


def serve(handler, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def request(method, path, body=None, headers=None, port=GATE_PORT, raw=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    conn.request(method, path, data, headers or {"Content-Type": "application/json"})
    response = conn.getresponse()
    out = response.read()
    conn.close()
    try:
        return response.status, json.loads(out)
    except ValueError:
        return response.status, out


class Gate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.worker = serve(Worker, WORKER_PORT)
        cls.elsewhere = serve(Elsewhere, ELSEWHERE_PORT)
        Worker.image = jpeg()

    @classmethod
    def tearDownClass(cls):
        for server in (cls.worker, cls.elsewhere):
            server.shutdown()
            server.server_close()

    def setUp(self):
        Worker.mode, Worker.delay, Worker.seen = "ok", 0, []
        self.dir = Path(tempfile.mkdtemp(prefix="media-gate-test-"))
        self.secret_file = self.dir / "secret"
        self.secret_file.write_text(SECRET + "\n")
        self.secret_file.chmod(0o600)
        self.gate = None
        self.logs = []

    def tearDown(self):
        self.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def start(self, *extra, port=GATE_PORT):
        self.gate = subprocess.Popen(
            [sys.executable, "-I", str(HERE / "media_gate.py"), "--listen", f"127.0.0.1:{port}",
             "--upstream", f"http://127.0.0.1:{WORKER_PORT}/", "--secret-file", str(self.secret_file),
             "--state", str(self.dir / "state"), *extra],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                return
            except OSError:
                if self.gate.poll() is not None:
                    self.fail("the gate exited: " + self.gate.stdout.read())
                time.sleep(0.05)
        self.fail("the gate did not start listening")

    def stop(self):
        if self.gate:
            self.gate.terminate()
            self.logs.append(self.gate.communicate(timeout=10)[0])
            self.gate = None

    def run_alone(self, *args):
        return subprocess.run([sys.executable, "-I", str(HERE / "media_gate.py"), *args],
                              capture_output=True, text=True, timeout=10)

    # A signed job.

    def test_signed_frame_reaches_the_worker_with_only_its_three_fields(self):
        self.start()
        status, reply = request("POST", "/", proof(at_ms=2500))
        self.assertEqual(status, 200, reply)
        self.assertEqual(reply["encoder"], "h264_nvenc")
        self.assertEqual(base64.b64decode(reply["image"]), Worker.image)
        self.assertEqual(set(reply), {"result", "width", "height", "duration_ms", "image", "encoder"})
        [seen] = Worker.seen
        self.assertEqual(seen["path"], "/")
        self.assertEqual(seen["body"], {"kind": "frame", "clip": "orbit", "at_ms": 2500})
        self.assertFalse(any(h.lower().startswith("livepeer") for h in seen["headers"]))

    def test_metadata_with_at_ms_left_out_signs_as_zero(self):
        self.start()
        status, reply = request("POST", "/whatever/the/node/appends?x=1", proof("metadata", "sunrise", at_ms=0, with_at_ms=False))
        self.assertEqual(status, 200, reply)
        self.assertNotIn("image", reply)
        self.assertEqual(Worker.seen[0]["body"], {"kind": "metadata", "clip": "sunrise", "at_ms": 0})

    def test_a_chunked_body_is_read(self):
        self.start()
        data = json.dumps(proof()).encode()
        raw = b"".join(f"{len(p):x}\r\n".encode() + p + b"\r\n" for p in (data[:20], data[20:])) + b"0\r\n\r\n"
        status, reply = request("POST", "/", raw=raw, headers={"Transfer-Encoding": "chunked"})
        self.assertEqual(status, 200, reply)

    # Refusals before the GPU.

    def test_direct_requests_without_a_good_proof_never_reach_the_worker(self):
        self.start()
        good = proof()
        extra = proof()
        extra["prompt"] = "x"
        extra_auth = proof()
        extra_auth["_auth"]["key"] = "x"
        cases = {
            "no proof": (400, {"kind": "frame", "clip": "orbit", "at_ms": 0}),
            "wrong secret": (401, proof(secret="6a" * 32)),
            "changed clip": (401, {**good, "clip": "sunrise"}),
            "changed at_ms": (401, {**good, "at_ms": 1001}),
            "extra field": (400, extra),
            "extra auth field": (400, extra_auth),
            "bool at_ms": (400, {**good, "at_ms": True}),
            "float at_ms": (400, {**good, "at_ms": 1000.0}),
            "at_ms past the end": (400, proof(at_ms=8000)),
            "unknown clip": (400, proof(clip="../etc/passwd")),
            "unknown kind": (400, proof(kind="transcode")),
            "upper-case nonce": (400, proof(nonce="AB" * 16)),
            "short mac": (400, {**good, "_auth": {**good["_auth"], "mac": "ab"}}),
            "string ts": (400, {**good, "_auth": {**good["_auth"], "ts": str(good["_auth"]["ts"])}}),
        }
        for name, (want, body) in cases.items():
            with self.subTest(name):
                self.assertEqual(request("POST", "/", body)[0], want)
        raws = {
            "not JSON": (400, b"kind=frame"),
            "a list": (400, b"[]"),
            "duplicate key": (400, json.dumps(good).replace('"kind": "frame"', '"kind": "frame", "kind": "frame"').encode()),
            "too large": (413, b" " * 5000),
        }
        for name, (want, raw) in raws.items():
            with self.subTest(name):
                self.assertEqual(request("POST", "/", raw=raw)[0], want)
        self.assertEqual(request("POST", "/", raw=json.dumps(good).encode(),
                                 headers={"Content-Length": "10", "Transfer-Encoding": "chunked"})[0], 400)
        self.assertEqual(request("GET", "/")[0], 404)
        self.assertEqual(request("PUT", "/", good)[0], 501)
        self.assertEqual(Worker.seen, [])

    def test_stale_future_and_replayed_proofs_are_refused(self):
        self.start()
        now = int(time.time())
        self.assertEqual(request("POST", "/", proof(ts=now - 61))[0], 401)
        self.assertEqual(request("POST", "/", proof(ts=now + 61))[0], 401)
        body = proof()
        self.assertEqual(request("POST", "/", body)[0], 200)
        self.assertEqual(request("POST", "/", body)[0], 409)
        # The same nonce under another job is still a replay.
        again = proof(clip="sunrise", nonce=body["_auth"]["nonce"])
        self.assertEqual(request("POST", "/", again)[0], 409)
        self.assertEqual(len(Worker.seen), 1)

    def test_a_restart_forgets_neither_nonces_nor_the_hours_jobs(self):
        self.start("--per-hour", "2")
        used = proof()
        self.assertEqual(request("POST", "/", used)[0], 200)
        self.assertEqual(request("POST", "/", proof())[0], 200)
        self.assertEqual(request("POST", "/", proof())[0], 429)
        self.stop()
        self.start("--per-hour", "3")
        self.assertEqual(request("POST", "/", used)[0], 409)
        self.assertEqual(request("POST", "/", proof())[0], 200)
        self.assertEqual(request("POST", "/", proof())[0], 429)
        self.assertEqual(request("GET", "/health")[0], 503)
        self.assertEqual(len(Worker.seen), 3)
        db = self.dir / "state" / "media-gate.sqlite"
        self.assertEqual(db.stat().st_mode & 0o077, 0)

    def test_one_job_at_a_time_and_a_busy_refusal_keeps_its_nonce(self):
        self.start()
        Worker.delay = 1.5
        first = threading.Thread(target=lambda: request("POST", "/", proof()))
        first.start()
        time.sleep(0.5)
        second = proof()
        self.assertEqual(request("POST", "/", second)[0], 503)
        first.join()
        Worker.delay = 0
        self.assertEqual(request("POST", "/", second)[0], 200)

    # Health.

    def test_health_follows_the_worker(self):
        self.start()
        status, reply = request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(reply["jobs_left_this_hour"], 60)
        Worker.mode = "unhealthy"
        self.assertEqual(request("GET", "/health")[0], 503)
        self.worker.shutdown()
        self.worker.server_close()
        try:
            self.assertEqual(request("GET", "/health")[0], 503)
            self.assertEqual(request("POST", "/", proof())[0], 502)
        finally:
            type(self).worker = serve(Worker, WORKER_PORT)

    # The worker's answer.

    def test_a_worker_answer_of_the_wrong_shape_is_refused(self):
        self.start("--job-timeout", "1")
        for mode, want in (("no-encoder", 502), ("not-jpeg", 502), ("huge", 502), ("redirect", 502),
                           ("busy", 503), ("trickle", 504)):
            with self.subTest(mode):
                Worker.mode = mode
                self.assertEqual(request("POST", "/", proof())[0], want)
        Worker.mode = "ok"
        Worker.delay = 2
        self.assertEqual(request("POST", "/", proof())[0], 504)
        self.assertEqual(Elsewhere.hits, 0)

    # Logs and configuration.

    def test_the_log_holds_no_proof_path_or_secret(self):
        self.start()
        body = proof()
        request("POST", "/secret-path-xyz", body)
        request("POST", "/", proof(secret="6a" * 32))
        self.stop()
        text = "".join(self.logs)
        self.assertIn("status=200", text)
        self.assertIn("status=401", text)
        for leak in (SECRET, body["_auth"]["nonce"], body["_auth"]["mac"], "secret-path-xyz", str(self.dir)):
            self.assertNotIn(leak, text)

    def test_it_refuses_to_start_off_loopback_or_without_a_good_secret(self):
        common = ["--upstream", f"http://127.0.0.1:{WORKER_PORT}/", "--state", str(self.dir / "s")]
        bad = self.run_alone("--listen", "0.0.0.0:36221", "--secret-file", str(self.secret_file), *common)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("loopback", bad.stderr)
        self.secret_file.write_text(SECRET.upper())
        bad = self.run_alone("--listen", "127.0.0.1:36221", "--secret-file", str(self.secret_file), *common)
        self.assertNotEqual(bad.returncode, 0)
        self.assertNotIn(SECRET.upper(), bad.stderr)
        bad = self.run_alone("--listen", "127.0.0.1:36221", "--secret-file", str(self.dir / "none"), *common)
        self.assertNotEqual(bad.returncode, 0)
        self.secret_file.write_text(SECRET)
        bad = self.run_alone("--listen", "127.0.0.1:36221", "--secret-file", str(self.secret_file),
                             "--upstream", "http://user:pw@127.0.0.1:1/", "--state", str(self.dir / "s"))
        self.assertNotEqual(bad.returncode, 0)

    # Through the real node.

    @unittest.skipUnless(os.environ.get("LP2_NODE_BIN"), "set LP2_NODE_BIN to the pinned livepeer-orchestrator")
    def test_signed_jobs_pass_through_the_pinned_node_unchanged(self):
        self.start()
        node_dir = self.dir / "node"
        node_dir.mkdir()
        (node_dir / "runners.toml").write_text(f"""[[Runners]]
ID = "media"
RunnerURL = "http://127.0.0.1:{GATE_PORT}"
App = "media"
Mode = "single-shot"
Status = "ready"
Capacity = 1
HealthURL = "http://127.0.0.1:{GATE_PORT}/health"
HealthCode = 200
""")
        node = subprocess.Popen(
            [os.environ["LP2_NODE_BIN"], "--config=", "--data-dir", str(node_dir), "--listen", f"127.0.0.1:{NODE_PORT}",
             "--metrics-listen", f"127.0.0.1:{NODE_METRICS}", "--runner-config", str(node_dir / "runners.toml"),
             "--runner-grants", "127.0.0.1", "--health-grants", f"127.0.0.1:{GATE_PORT}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 30
            while True:
                try:
                    _, listed = request("GET", "/discovery", port=NODE_PORT)
                    if any(r.get("app") == "media" for o in listed for r in o.get("runners") or []):
                        break
                except OSError:
                    pass
                self.assertLess(time.monotonic(), deadline, "the node never listed the gate's runner")
                time.sleep(0.5)
            body = proof(at_ms=4321)
            status, reply = request("POST", "/apps/media/app", body, port=NODE_PORT)
            self.assertEqual(status, 200, reply)
            self.assertEqual(reply.get("encoder"), "h264_nvenc", reply)
            self.assertEqual(request("POST", "/apps/media/app/extra/path", body, port=NODE_PORT)[0], 409)
            self.assertEqual(request("POST", "/apps/media/app", proof(secret="6a" * 32), port=NODE_PORT)[0], 401)
            self.assertEqual([s["body"] for s in Worker.seen], [{"kind": "frame", "clip": "orbit", "at_ms": 4321}])
        finally:
            node.terminate()
            node.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
