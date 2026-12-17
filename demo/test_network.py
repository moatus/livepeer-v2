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
                            (edge / "operator-Harbor.json", {"address": "0xharbor", "keystore": str(edge / "key")})):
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
        self.assertEqual(argv[-3:], ["edge", "--remote", "hub.example"])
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

    def test_a_hub_that_does_not_answer_is_refused(self):
        self.hub = None
        self.refused(2, "does not answer")

    def test_another_chain_is_refused(self):
        self.hub = SAVED | {"id": "0xother"}
        self.refused(1, "different network")

    def test_another_harbor_is_refused(self):
        self.hub = SAVED | {"nodes": [{"name": "Harbor", "node": "0xother"}]}
        self.refused(1, "does not list the saved Harbor")


if __name__ == "__main__":
    unittest.main()
