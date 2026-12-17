"""Checks of demo/network reconnect, on saved state in a temporary folder.

    python3 demo/test_network.py

systemd, SSH and the network's ports are replaced: no service, machine or
running network is touched.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("demo_network", str(HERE / "network"))
network = importlib.util.module_from_spec(importlib.util.spec_from_loader("demo_network", loader))
loader.exec_module(network)

SAVED = {"id": "0xchain", "nodes": [{"name": "Harbor", "node": "0xharbor"}]}


class Reconnect(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        edge = self.state / "edge"
        edge.mkdir()
        for path, value in ((self.state / "remote.json", {"host": "hub.example", "dir": "lp2"}),
                            (edge / "network.json", {"id": "0xchain", "nodes": []}), (edge / "pw", ""), (edge / "key", ""),
                            (edge / "operator-Harbor.json", {"address": "0xharbor", "key": "0xkey", "keystore": str(edge / "key")})):
            path.write_text(json.dumps(value))
        self.unit, self.hub, self.serving = "inactive", SAVED, False
        self.systemctl, self.started, self.ssh = [], [], []

    def run_it(self):
        """(exit status, what it said), with the saved files checked unchanged."""
        def systemctl(*argv):
            self.systemctl.append(argv[0])
            return subprocess.CompletedProcess(argv, 0, self.unit + "\n", "")

        def systemd_run(argv, **_):
            self.started.append(argv)
            self.unit, self.serving = "active", True

        def run(argv, **_):
            self.assertEqual(argv[0], "ssh")
            self.ssh.append(argv)
            return subprocess.CompletedProcess(argv, 0 if self.hub else 255, json.dumps(self.hub), "unreachable")

        def ask(port, path, *_, **__):
            if not self.serving:
                return None, {}
            return 200, self.hub if path == "/network.json" else {"offered": list(network.KINDS)}

        def files():
            return {p: p.read_bytes() for p in self.state.rglob("*") if p.is_file()}

        before, said = files(), io.StringIO()
        with mock.patch.multiple(network, STATE=self.state, systemctl=systemctl, ask=ask, use_tools=mock.DEFAULT,
                                 log_tail=lambda *_: ""), \
                mock.patch.object(network.c, "sh", systemd_run), mock.patch.object(network.subprocess, "run", run), \
                mock.patch.object(network.time, "sleep", side_effect=self.recover), \
                mock.patch.dict(network.os.environ, {"PATH": "/pinned"}), \
                mock.patch.object(sys, "argv", ["network", "reconnect"]), contextlib.redirect_stdout(said):
            code = network.main()
        self.assertEqual(files(), before)
        return code, said.getvalue()

    def recover(self, _seconds):
        self.serving = True

    def refused(self, code, words):
        got, said = self.run_it()
        self.assertEqual(got, code, said)
        self.assertIn(words, said)
        self.assertEqual(self.started, [])
        self.assertNotIn("stop", self.systemctl)

    def test_a_healthy_edge_is_left_alone(self):
        self.unit, self.serving = "active", True
        self.refused(0, "healthy; nothing was changed")
        self.assertEqual(self.ssh, [])

    def test_an_edge_that_is_down_is_started_on_the_same_network(self):
        code, said = self.run_it()
        self.assertEqual(code, 0, said)
        [argv] = self.started
        for part in ("--unit=lp2-network-edge", "--property=Restart=always", "--setenv=PATH=/pinned"):
            self.assertIn(part, argv)
        self.assertIn("--property=RestartPreventExitStatus=3", argv)
        self.assertEqual(argv[-6:], ["edge", "--remote", "hub.example", "--only", "0xchain", "0xharbor"])
        [ssh] = self.ssh
        self.assertRegex(ssh[-1], r"^curl -fsS -m 10 http://127\.0\.0\.1:\d+/network\.json$")  # a read, and no more

    def test_a_running_edge_still_coming_up_is_waited_for(self):
        self.unit = "active"
        self.refused(0, "leaving it to recover")

    def test_no_saved_state_is_refused(self):
        for name in ("remote.json", "edge/network.json", "edge/operator-Harbor.json", "edge/key"):
            with self.subTest(name):
                self.setUp()
                (self.state / name).unlink()
                self.refused(2, "no complete saved two-machine network")

    def test_badly_typed_saved_state_is_refused(self):
        for name, value in (("remote.json", []), ("remote.json", {"host": 5}), ("edge/network.json", "0xchain"),
                            ("edge/network.json", {"id": None}), ("edge/operator-Harbor.json", []),
                            ("edge/operator-Harbor.json", {"address": "0xharbor", "key": "0xkey", "keystore": 5}),
                            ("edge/operator-Harbor.json", {"address": "0xharbor"})):
            with self.subTest(name, value=value):
                self.setUp()
                (self.state / name).write_text(json.dumps(value))
                self.refused(2, "no complete saved two-machine network")

    def test_an_edge_that_refused_is_not_waited_for(self):
        def refuse(_seconds):
            self.unit = "failed"
        self.unit = "active"
        self.recover = refuse
        self.refused(1, "the edge stopped")

    def test_a_hub_that_does_not_answer_is_refused(self):
        self.hub = None
        self.refused(2, "does not answer")

    def test_another_chain_is_refused(self):
        self.hub = SAVED | {"id": "0xother"}
        self.refused(1, "different network")

    def test_another_harbor_is_refused(self):
        self.hub = SAVED | {"nodes": [{"name": "Harbor", "node": "0xother"}]}
        self.refused(1, "does not list the saved Harbor")

    def run_edge(self, *only, lose_operator=False):
        """The edge's own run on the saved state: (exit status, what it said,
        the Harbor addresses it ran as). It ends where its keep-up loop begins."""
        ran, said = [], io.StringIO()
        saved = self.state / "edge" / "operator-Harbor.json"

        def start(name, *_):
            if name == "media-runner" and lose_operator:
                saved.unlink()

        def operate(*_):
            ran.append(json.loads(saved.read_text())["address"] if saved.is_file() else "new")

        def ask(_port, path, *_, **__):
            return 200, self.hub | {"contracts": {}} if path == "/network.json" else {}

        with mock.patch.multiple(network, STATE=self.state, ask=ask, operate=operate, build=mock.DEFAULT,
                                 tunnel=mock.DEFAULT, beat=mock.DEFAULT), \
                mock.patch.multiple(network.c, RUN=None, RPC_FILE=None, LOG=None, C={}, start=start,
                                    fetch_node=mock.DEFAULT, cleanup=mock.DEFAULT), \
                mock.patch.object(network.signal, "signal"), \
                mock.patch.object(sys, "argv", ["network", "edge", "--remote", "hub.example", *only]), \
                contextlib.redirect_stdout(said):
            try:
                code = network.main()
            except SystemExit as error:
                code = error.code
            finally:
                if network.c.LOG:
                    network.c.LOG.close()
        return code, said.getvalue(), ran

    def keys(self):
        return {p.name: p.read_bytes() for p in (self.state / "edge").iterdir() if p.is_file() and p.name != "demo.log"}

    def reconnected(self):
        """The arguments that the service reconnect starts holds its edge to."""
        self.assertEqual(self.run_it()[0], 0)
        return self.started[0][-3:]

    def test_the_reconnected_edge_runs_as_the_saved_harbor(self):
        only, before = self.reconnected(), self.keys()
        self.assertEqual(self.run_edge(*only)[2], ["0xharbor"])
        self.assertEqual(self.keys(), before)

    def test_a_hub_swapped_after_the_check_costs_no_keys(self):
        only, before = self.reconnected(), self.keys()
        for hub in (SAVED | {"id": "0xother"}, SAVED | {"nodes": []}):
            with self.subTest(hub):
                self.hub = hub
                for _ in range(2):  # and the same when it is tried again
                    code, said, ran = self.run_edge(*only)
                    self.assertEqual((code, ran), (network.REFUSED, []), said)
                    self.assertEqual(self.keys(), before)

    def test_an_operator_lost_after_the_check_is_not_made_again(self):
        only = self.reconnected()
        code, said, ran = self.run_edge(*only, lose_operator=True)  # while the media worker starts
        self.assertEqual((code, ran), (network.REFUSED, []), said)
        code, said, ran = self.run_edge(*only)
        self.assertEqual((code, ran), (network.REFUSED, []), said)

    def test_a_fresh_start_still_joins_a_new_network(self):
        self.hub = SAVED | {"id": "0xother"}
        self.assertEqual(self.run_edge()[2], ["new"])
        self.assertEqual(json.loads((self.state / "edge" / "network.json").read_text())["id"], "0xother")


if __name__ == "__main__":
    unittest.main()
