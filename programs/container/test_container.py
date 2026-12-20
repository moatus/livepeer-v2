"""The operator container's own runners, and the example word-count runner.

    python3 -m unittest test_container          (from this folder)

The entrypoint runs with stand-ins for lp2-stake, the node, the responder,
the explorer and lp2-observe, which record what they are started with, and
the real jq and sh. The stand-in lp2-observe checks a runners file the way
the agreed one is called (--check-runners FILE --listen --upstream) and
refuses one holding "refuse-me"; the real rules are lp2-observe's own tests.
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENTRYPOINT = HERE / "entrypoint"
PAYER = "0x" + "ab" * 20
SECRET_LOOKING = "0x" + "cd" * 20   # a payer that must never appear in a log


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def runner(app: str, port: int, capacity: int = 1, payers=(PAYER,)) -> dict:
    return {"app": app, "port": port, "capacity": capacity, "payers": list(payers)}


STAKE = textwrap.dedent("""\
    #!/bin/sh
    ks=
    while [ $# -gt 0 ]; do
        case $1 in --keystore-file) ks=$2; shift 2 ;; --*) shift 2 ;; *) break ;; esac
    done
    case $1 in
    new-key) n=$(($(cat "$FAKE_DIR/keys" 2>/dev/null || echo 0) + 1)); echo $n >"$FAKE_DIR/keys"
        printf '{"address":"%040d"}' $n >"$ks" ;;
    state) printf 'chain_id=474747\\nround=5\\nregistered=true\\noperator=0x%040d\\nproposed=0x%040d\\nnode_lpt=0\\n' 2 0
        printf 'holder_lpt=0\\nstaying=1\\nbond_now=1\\nnode_eth=1\\nholder_eth=1\\nholder_usdc=0\\nshares_fees=true\\n' ;;
    *) echo "nothing due" ;;
    esac
    """)
# A program that records its arguments, one per line, and runs on; with
# -h it lists the flags given in FLAGS the way Go's flag package does.
RECORDER = textwrap.dedent("""\
    #!/bin/sh
    if [ "${1:-}" = -h ]; then
        for f in @FLAGS@; do printf '  -%s string\\n' "$f"; done >&2
        exit 0
    fi
    @CHECK@
    printf '%s\\n' "$@" >"$FAKE_DIR/args.$(basename "$0")"
    exec sleep 600
    """)
OBSERVE_CHECK = textwrap.dedent("""\
    if [ "${1:-}" = --check-runners ]; then
        printf '%s\\n' "$@" >"$FAKE_DIR/check-args"
        if grep -q refuse-me "$2"; then echo "runner 1: app is reserved" >&2; exit 1; fi
        echo "runners: valid"
        exit 0
    fi""")


class Entrypoint(unittest.TestCase):
    def setUp(self):
        if not shutil.which("jq"):
            self.skipTest("jq is not installed: the entrypoint's reader was not run")
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.data = self.dir / "data"
        self.data.mkdir()
        self.runners = self.dir / "runners.json"
        self.runners.write_text('{"runners":[]}\n')
        self.discovery = self.dir / "discovery.json"
        self.discovery.write_text(json.dumps([{"runners": [{"app": "light"}]}]))
        deployment = {"testnet": "t", "chain_id": 474747, "first_block": 1, "sender_url": "http://127.0.0.1:1",
                      "contracts": {k: "0x" + "0" * 39 + str(i) for i, k in enumerate(
                          ("Controller", "Parameters", "StakeLedger", "Claims", "TestLPT", "MockUSDC"))},
                      "node": {"job_price_usd": "0.999999", "price_unit": "fixed", "wei_per_usd": "1000000",
                               "ticket_face_value": "1000000", "ticket_win_prob": str(2 ** 256 - 2)}}
        self.deployment = deployment
        (self.dir / "deployment.json").write_text(json.dumps(deployment))
        self.programs(observe_check=True, explorer_runners=True)

    def programs(self, observe_check: bool, explorer_runners: bool) -> None:
        explorer = "operator runner-port runners" if explorer_runners else "operator"
        progs = {
            "lp2-stake": STAKE,
            "curl": f"#!/bin/sh\ncat '{self.discovery}'\n",
            "lp2-responder": "#!/bin/sh\nexec sleep 600\n",
            "livepeer-orchestrator": RECORDER.replace("@FLAGS@", "").replace("@CHECK@", ""),
            "lp2-explorer": RECORDER.replace("@FLAGS@", explorer).replace("@CHECK@", ""),
            "lp2-observe": RECORDER.replace("@FLAGS@", "check-runners runners native-payers native-price" if observe_check else "activity")
                                  .replace("@CHECK@", OBSERVE_CHECK if observe_check else ""),
        }
        if not shutil.which("flock"):
            progs["flock"] = "#!/bin/sh\nexit 0\n"
        for p, text in progs.items():
            (self.bin / p).write_text(text)
            (self.bin / p).chmod(0o755)

    def env(self, **extra) -> dict:
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "LP2_DATA": str(self.data), "LP2_POLL": "0.1",
               "LP2_DEPLOYMENT": str(self.dir / "deployment.json"), "LP2_RPC_URL": "http://127.0.0.1:1",
               "LP2_PUBLIC_URL": "https://node.example", "LP2_LISTEN_PORT": "8935", "LP2_OBSERVE": "1",
               "LP2_RUNNERS": str(self.runners), "FAKE_DIR": str(self.dir)}
        env.update(extra)
        return {k: v for k, v in env.items() if v is not None}

    def write(self, *runners: dict) -> None:
        self.runners.write_text(json.dumps({"runners": list(runners)}))

    def check(self, **extra) -> tuple[int, str]:
        done = subprocess.run(["sh", str(ENTRYPOINT), "check-runners"], env=self.env(**extra),
                              capture_output=True, text=True, timeout=30)
        return done.returncode, done.stdout + done.stderr

    def start(self, **extra) -> str:
        """The entrypoint, run until the node is up (LP2_TEST_HOLD), then killed."""
        for f in self.dir.glob("args.*"):
            f.unlink()
        p = subprocess.Popen(["sh", str(ENTRYPOINT)], env=self.env(LP2_TEST_HOLD="started", **extra),
                             start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = b""
        try:
            os.set_blocking(p.stdout.fileno(), False)
            end = time.time() + 30
            while b"holding after started" not in out and p.poll() is None and time.time() < end:
                time.sleep(0.05)
                out += p.stdout.read() or b""
            # The children write their arguments as they start.
            while not (self.dir / "args.livepeer-orchestrator").exists() and time.time() < end:
                time.sleep(0.05)
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait(timeout=10)
            out += p.stdout.read() or b""
            p.stdout.close()
        text = out.decode()
        self.assertIn("holding after started", text)
        self.assertNotIn(SECRET_LOOKING, text)
        self.assertNotIn(PAYER, text)
        return text

    def args(self, program: str) -> list[str]:
        f = self.dir / f"args.{program}"
        return f.read_text().splitlines() if f.exists() else []

    def toml(self) -> str:
        return (self.data / "node" / "runners.toml").read_text()

    # check-runners

    def test_the_kits_empty_file_is_valid_and_serves_the_built_in_runners_only(self):
        code, said = self.check()
        self.assertEqual(code, 0, said)
        self.assertIn("no runners of your own", said)
        self.assertFalse((self.dir / "check-args").exists(), "the empty file needs no checker")

    def test_a_valid_file_says_what_the_node_will_list(self):
        self.write(runner("word-count", 19120), runner("echo-json", 19121, 2, [SECRET_LOOKING]))
        code, said = self.check()
        self.assertEqual(code, 0, said)
        self.assertIn("word-count: POST /apps/word-count/app, served by the sidecar on 127.0.0.1:19120, capacity 1", said)
        self.assertIn("echo-json: POST /apps/echo-json/app, served by the sidecar on 127.0.0.1:19121, capacity 2", said)
        self.assertIn("docker compose up -d --force-recreate", said)
        self.assertNotIn(SECRET_LOOKING, said)
        self.assertEqual((self.dir / "check-args").read_text().split(),
                         ["--check-runners", str(self.runners), "--listen", "0.0.0.0:8935",
                          "--upstream", "http://127.0.0.1:18935"])
        self.assertEqual(list(self.data.iterdir()), [], "a check touches no data")

    def test_a_refused_file_says_why_and_exits_1(self):
        self.write(runner("refuse-me", 19120))
        code, said = self.check()
        self.assertEqual(code, 1, said)
        self.assertIn("refused: runner 1: app is reserved", said)
        self.assertIn("built-in runners only", said)

    def test_the_nodes_own_ports_are_refused(self):
        self.write(runner("word-count", 19120))
        code, said = self.check(LP2_EXPLORER_LISTEN="0.0.0.0:19120")
        self.assertEqual(code, 1, said)
        self.assertIn("port 19120 is one of the node's own", said)

    def test_own_runners_need_the_observer(self):
        self.write(runner("word-count", 19120))
        code, said = self.check(LP2_OBSERVE="0")
        self.assertEqual(code, 1, said)
        self.assertIn("set LP2_OBSERVE=1", said)
        code, said = self.check(LP2_OBSERVE="0", LP2_RUNNERS=None)
        self.assertEqual(code, 0, said)

    def test_own_runners_need_paid_terms(self):
        self.write(runner("word-count", 19120))
        node = self.deployment["node"]
        for name, change in (("a free price", {"job_price_usd": "0"}), ("no price", {"job_price_usd": None}),
                             ("a price below 1 wei", {"job_price_usd": "0.0000009"}),
                             ("a price as an exponent", {"job_price_usd": "1e-3"}),
                             ("a negative price", {"job_price_usd": "-1"}),
                             ("no wei per USD", {"wei_per_usd": "0"}), ("another unit", {"price_unit": "seconds"}),
                             ("no unit", {"price_unit": None}), ("a zero face value", {"ticket_face_value": "000"}),
                             ("a zero winning probability", {"ticket_win_prob": "0"})):
            doc = {**self.deployment, "node": {k: v for k, v in {**node, **change}.items() if v is not None}}
            (self.dir / "deployment.json").write_text(json.dumps(doc))
            with self.subTest(name):
                code, said = self.check()
                self.assertEqual(code, 1, said)
                self.assertIn("your own runners need a deployment whose jobs are paid", said)
        for price, wei in (("0.000001", "1000000"), ("1", "1"), ("0.01", "1000000")):   # exactly 1 wei, and more
            doc = {**self.deployment, "node": {**node, "job_price_usd": price, "wei_per_usd": wei}}
            (self.dir / "deployment.json").write_text(json.dumps(doc))
            with self.subTest(price=price, wei=wei):
                self.assertEqual(self.check()[0], 0)
        doc = {**self.deployment, "node": {**node, "job_price_usd": "0"}}
        (self.dir / "deployment.json").write_text(json.dumps(doc))
        said = self.start()
        self.assertIn("your runners are NOT served", said)
        self.assertEqual(self.toml().count("[[Runners]]"), 1)
        self.assertNotIn("--runners", self.args("lp2-observe"))

    def test_an_image_whose_observer_cannot_check_exits_2(self):
        self.programs(observe_check=False, explorer_runners=False)
        self.write(runner("word-count", 19120))
        code, said = self.check()
        self.assertEqual(code, 2, said)

    def test_a_missing_file_or_a_folder_is_refused(self):
        self.runners.unlink()
        self.runners.mkdir()   # what Docker leaves when the file was missing
        code, said = self.check()
        self.assertEqual(code, 1, said)
        self.assertIn('write {"runners":[]} into runners.json', said)

    # A start

    def test_the_default_start_is_unchanged(self):
        said = self.start()
        self.assertEqual(self.toml().count("[[Runners]]"), 1)
        self.assertNotIn("--runners", self.args("lp2-observe"))
        explorer = self.args("lp2-explorer")
        self.assertEqual(explorer[explorer.index("--runner-port") + 1], "8935")
        self.assertNotIn("--runners", explorer)
        self.assertFalse((self.data / "runners.json").exists())
        self.assertNotIn("your runner", said)

    def test_native_runners_register_with_the_nodes_secret_and_are_served_to_their_payers(self):
        secret = self.dir / "native.secret"
        secret.write_text("s" * 64)
        native = self.dir / "native.toml"
        native.write_text('# mine\n[[Runners]]\nID = "r-a_2"\nApp = "media/ffmpeg-info"\n'
                          'RunnerURL = "http://127.0.0.1:9100"\n[Runners.PriceInfo]\nPrice = 0.999999\n')
        said = self.start(LP2_NATIVE_PAYERS=f"{PAYER},{SECRET_LOOKING}", LP2_NATIVE_SECRET_FILE=str(secret),
                          LP2_NATIVE_RUNNERS=str(native), LP2_NATIVE_GRANTS="172.18.0.0/16,10.1.2.3:9000")
        node = self.args("livepeer-orchestrator")
        self.assertEqual(node[node.index("--bootstrap-secret-file") + 1], str(secret))
        listen = node[node.index("--listen") + 1]
        self.assertEqual(node[node.index("--runner-service-url") + 1], "http://" + listen)
        self.assertTrue(listen.startswith("127.0.0.1:"))
        self.assertEqual(node[node.index("--health-grants") + 1].split(",")[-3:], ["127.0.0.1", "172.18.0.0/16", "10.1.2.3:9000"])
        self.assertEqual(node[node.index("--runner-grants") + 1], "127.0.0.1,172.18.0.0/16,10.1.2.3:9000")
        self.assertIn('ID = "light"', self.toml())     # the relay stays on by default
        self.assertIn('ID = "r-a_2"', self.toml())
        observe = self.args("lp2-observe")
        self.assertEqual(observe[observe.index("--native-payers") + 1], f"{PAYER},{SECRET_LOOKING}")
        self.assertEqual(observe[observe.index("--native-price") + 1], "0.999999")
        self.assertEqual(observe[observe.index("--builtin") + 1], "light")
        self.assertIn("served to 2 payer(s)", said)
        self.assertNotIn("s" * 32, said)

    def test_without_the_relay_the_node_serves_native_runners_alone(self):
        secret = self.dir / "native.secret"
        secret.write_text("s" * 64)
        self.discovery.write_text("[]")
        said = self.start(LP2_RELAY="0", LP2_NATIVE_PAYERS=PAYER, LP2_NATIVE_SECRET_FILE=str(secret))
        self.assertIn("no light relay (LP2_RELAY=0)", said)
        self.assertEqual(self.toml(), "")
        node = self.args("livepeer-orchestrator")
        self.assertNotIn("--runner-config", node)
        self.assertIn("--bootstrap-secret-file", node)
        # lp2-observe gives the IDs light and media no route of their own:
        # a native app the node lists with one is paid for by its payers.
        observe = self.args("lp2-observe")
        self.assertEqual(observe[observe.index("--builtin") + 1], "")

    def test_the_observer_is_told_the_built_in_apps_the_node_has(self):
        for env, want in ((dict(), "light"), (dict(LP2_MEDIA="1"), "light,media"),
                          (dict(LP2_MEDIA="1", LP2_RELAY="0"), "media")):
            with self.subTest(**env):
                if env.get("LP2_RELAY") == "0":
                    self.discovery.write_text("[]")
                self.start(**env)
                observe = self.args("lp2-observe")
                self.assertEqual(observe[observe.index("--builtin") + 1], want)

    def test_native_settings_that_are_refused(self):
        secret = self.dir / "native.secret"
        secret.write_text("s" * 64)
        bad = self.dir / "bad.toml"
        bad.write_text('Listen = "unsafe@0.0.0.0:1"\n[[Runners]]\n')
        cases = [
            (dict(LP2_NATIVE_PAYERS="0x12", LP2_NATIVE_SECRET_FILE=str(secret)), "entry 1 of LP2_NATIVE_PAYERS"),
            (dict(LP2_NATIVE_PAYERS=f"{PAYER},{PAYER}", LP2_NATIVE_SECRET_FILE=str(secret)), "twice"),
            (dict(LP2_NATIVE_PAYERS=PAYER), "no native runner can join"),
            (dict(LP2_NATIVE_SECRET_FILE=str(secret)), "without LP2_NATIVE_PAYERS"),
            (dict(LP2_NATIVE_PAYERS=PAYER, LP2_NATIVE_SECRET_FILE=str(secret), LP2_OBSERVE="0"), "set LP2_OBSERVE=1"),
            (dict(LP2_NATIVE_PAYERS=PAYER, LP2_NATIVE_RUNNERS=str(bad)), "must start with a [[Runners]] table"),
            (dict(LP2_RELAY="2"), "LP2_RELAY is not 1 or 0"),
            (dict(LP2_NATIVE_PAYERS=PAYER, LP2_NATIVE_SECRET_FILE=str(secret), LP2_NATIVE_GRANTS="0.0.0.0/0"), "wider than /8"),
            (dict(LP2_NATIVE_PAYERS=PAYER, LP2_NATIVE_SECRET_FILE=str(secret), LP2_NATIVE_GRANTS="evil.example"), "not IPs"),
        ]
        for extra, why in cases:
            done = subprocess.run(["sh", str(ENTRYPOINT)], env=self.env(**extra), capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 1, extra)
            self.assertIn(why, done.stdout + done.stderr)
            self.assertNotIn(PAYER, done.stdout + done.stderr)
            self.assertFalse((self.data / "keys").exists() and any((self.data / "keys").iterdir()), extra)

    def test_two_runners_then_a_rename_then_a_removal(self):
        self.write(runner("word-count", 19120), runner("echo-json", 19121, 3))
        self.discovery.write_text(json.dumps([{"runners": [{"app": "light"}, {"app": "word-count"}]}]))
        said = self.start()
        toml = self.toml()
        for app, port, cap in (("word-count", 19120, 1), ("echo-json", 19121, 3)):
            self.assertIn(f'ID = "{app}"\nRunnerURL = "http://127.0.0.1:{port}"\nApp = "{app}"\nMode = "single-shot"\n'
                          f'Status = "ready"\nCapacity = {cap}\nHealthURL = "http://127.0.0.1:{port}/health"', toml)
        self.assertEqual(toml.count("Price = 0.999999"), 3)
        node = self.args("livepeer-orchestrator")
        self.assertEqual(node[node.index("--health-grants") + 1].split(",")[1:], ["127.0.0.1:19120", "127.0.0.1:19121"])
        kept = str(self.data / "runners.json")
        self.assertEqual(self.args("lp2-observe")[-2:], ["--runners", kept])
        self.assertEqual(self.args("lp2-explorer")[-2:], ["--runners", kept])
        self.assertEqual(json.loads(Path(kept).read_text()), json.loads(self.runners.read_text()))
        self.assertIn("your runners listed: word-count", said)
        self.assertIn("your runners not listed yet, until their sidecar answers GET /health: echo-json (127.0.0.1:19121)",
                      said)

        self.write(runner("words", 19122))   # renamed and moved, on a restart
        self.start()
        self.assertNotIn("word-count", self.toml())
        self.assertIn('ID = "words"\nRunnerURL = "http://127.0.0.1:19122"', self.toml())

        self.runners.write_text('{"runners":[]}')   # removed
        self.start()
        self.assertEqual(self.toml().count("[[Runners]]"), 1)
        self.assertFalse((self.data / "runners.json").exists())
        self.assertNotIn("--runners", self.args("lp2-observe"))

    def test_a_refused_file_serves_the_built_in_runners(self):
        self.write(runner("refuse-me", 19120, payers=[SECRET_LOOKING]))
        said = self.start()
        self.assertIn("your runners are NOT served, the built-in ones are: runner 1: app is reserved", said)
        self.assertEqual(self.toml().count("[[Runners]]"), 1)
        self.assertNotIn("--runners", self.args("lp2-observe"))
        self.assertFalse((self.data / "runners.json").exists())


def word_count() -> tuple[subprocess.Popen, int]:
    """The word-count runner on a free loopback port, once it accepts."""
    port = free_port()
    proc = subprocess.Popen([sys.executable, "-I", str(HERE / "word-count" / "word_count.py")],
                            env={"WORD_COUNT_LISTEN": f"127.0.0.1:{port}", "PATH": os.environ["PATH"]},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    end = time.time() + 10
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            break
        except OSError:
            time.sleep(0.05)
    return proc, port


def call(port: int, method: str, path: str, body: bytes | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class WordCount(unittest.TestCase):
    def setUp(self):
        self.proc, self.port = word_count()
        self.addCleanup(self.stop)

    def stop(self) -> str:
        if self.proc.poll() is None:
            self.proc.terminate()
        return self.proc.communicate(timeout=10)[0].decode()

    def test_health_and_a_count(self):
        self.assertEqual(call(self.port, "GET", "/health"), (200, {"ok": True}))
        self.assertEqual(call(self.port, "POST", "/", b'{"text":"Livepeer works now"}'),
                         (200, {"words": 3, "characters": 18}))
        self.assertEqual(call(self.port, "POST", "/", '{"text":"  \u00fcn\u00efcode\\twords\\n here "}'.encode())[1]["words"], 3)

    def test_what_is_refused(self):
        for body in (b'{"text":"a","text":"b"}', b'{"text":1}', b'{"text":"a","x":1}', b'["text"]', b'not json',
                     b'{"text":NaN}', b'\xff\xfe', b"[" * 2000 + b"]" * 2000):
            with self.subTest(body=body[:20]):
                self.assertEqual(call(self.port, "POST", "/", body)[0], 400)
        self.assertEqual(call(self.port, "POST", "/", b'{"text":"' + b"a" * 5000 + b'"}')[0], 413)
        self.assertEqual(call(self.port, "POST", "/other", b'{"text":"a"}')[0], 404)
        self.assertEqual(call(self.port, "GET", "/")[0], 404)

    def test_no_request_is_logged(self):
        call(self.port, "POST", "/", b'{"text":"private words"}')
        call(self.port, "POST", "/", b'{"text":"private", "x": 1}')
        out = self.stop()
        self.assertNotIn("private", out)
        self.assertEqual(out.strip().splitlines(), [f"word-count: serving on 127.0.0.1:{self.port}"])

    def test_only_loopback(self):
        for listen in ("0.0.0.0:19120", "10.0.0.1:19120", "127.0.0.1:0", "127.0.0.1", "localhost:19120"):
            done = subprocess.run([sys.executable, "-I", str(HERE / "word-count" / "word_count.py")],
                                  env={"WORD_COUNT_LISTEN": listen}, capture_output=True, text=True, timeout=10)
            with self.subTest(listen=listen):
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("is not a loopback", done.stderr)


class Kit(unittest.TestCase):
    def test_the_kit_ships_an_empty_runners_file_and_mounts_it(self):
        self.assertEqual(json.loads((HERE / "kit" / "runners.json").read_text()), {"runners": []})
        compose = (HERE / "kit" / "compose.yml").read_text()
        self.assertIn("./runners.json:/kit/runners.json:ro", compose)
        self.assertIn("LP2_RUNNERS: /kit/runners.json", compose)
        overlay = (HERE / "kit" / "compose.word-count.yml").read_text()
        self.assertIn('network_mode: "service:node"', overlay)
        self.assertIn("build: ./word-count", overlay)
        self.assertNotIn("image:", overlay)
        self.assertNotIn("volumes", overlay)
        self.assertNotIn("ports", overlay)

    def test_caddy_passes_the_nodes_proxy_routes_to_native_runners_only(self):
        caddy = (HERE / "kit" / "Caddyfile").read_text()
        block = caddy[caddy.index("@native {"):]
        self.assertIn('expression `"{$LP2_NATIVE:}" == "1"`', block[:block.index("\n\t}")])
        native = re.compile(re.search(r"path_regexp (\S+)", block).group(1))
        for path in ("/run/abcdefgh234567qr", "/run/r-px/hello/x.json", "/apps/r_1/session/s1/app/a"):
            self.assertTrue(native.match(path), path)
        for path in ("/runners/heartbeat", "/runner/r1/session/s1/proxy", "/run/", "/ai/trickle/c1",
                     "/proxy/abc", "/apps/r1/session/s1/payment", "/refresh-payment"):
            self.assertFalse(native.match(path), path)

    def test_caddy_passes_own_runners_only_with_the_observer(self):
        caddy = (HERE / "kit" / "Caddyfile").read_text()
        self.assertIn('expression `"{$LP2_OBSERVE:1}" == "1"`', caddy)
        self.assertIn("path_regexp ^/apps/[a-z]([a-z0-9-]{0,30}[a-z0-9])?/app/?$", caddy)


def make_kit():
    loader = importlib.machinery.SourceFileLoader("make_kit", str(HERE / "make-kit"))
    spec = importlib.util.spec_from_loader("make_kit", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class ImageCheck(unittest.TestCase):
    """make-kit's check, run against stand-ins for an image's programs."""

    def lacks(self, observer_flags: str, entrypoint: str) -> list[str]:
        mk = make_kit()
        with tempfile.TemporaryDirectory() as d:
            for p in mk.PROGRAMS + mk.HELPERS:
                (Path(d) / p).write_text("#!/bin/sh\n")
            (Path(d) / "lp2-observe").write_text(
                "#!/bin/sh\nfor f in " + observer_flags + "; do printf '  -%s string\\n' $f; done >&2\n")
            (Path(d) / "lp2-explorer").write_text("#!/bin/sh\necho '  -runner-port string' >&2\n")
            (Path(d) / "lp2-node").write_text(entrypoint)
            for p in Path(d).iterdir():
                p.chmod(0o755)
            done = subprocess.run(["sh", "-c", mk.image_check()], env={"PATH": f"{d}:/usr/bin:/bin"},
                                  capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.split()

    def test_an_image_from_before_native_support_is_refused(self):
        # As the image before native support: the runners file is checked,
        # but neither program knows the native overlay's settings.
        self.assertEqual(self.lacks("activity check-runners runners", "#!/bin/sh\nLP2_RUNNERS=x\n"),
                         ["lp2-observe:native", "lp2-node:native"])
        # Native payers without the built-in list: the observer still routes
        # a disabled built-in ID to any payer.
        self.assertEqual(self.lacks("check-runners runners native-payers native-price",
                                    "#!/bin/sh\nLP2_NATIVE_PAYERS=x\n"),
                         ["lp2-observe:native", "lp2-node:native"])

    def test_this_trees_programs_pass(self):
        self.assertEqual(self.lacks("activity builtin check-runners native-payers native-price runners",
                                    ENTRYPOINT.read_text()), [])


if __name__ == "__main__":
    unittest.main()
