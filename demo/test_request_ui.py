"""Checks of the request page, over HTTP, on the real traffic service's limits,
and of what demo/network start waits for.

    python3 demo/test_request_ui.py

Needs aiohttp. The service's own Traffic takes every call; only the node it
would pay is replaced, so nothing is bought and no wallet or network is used.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "simulator")]

import request_ui

# Under another name, as the service runs: as __main__, not network_traffic.
spec = importlib.util.spec_from_file_location("traffic_service", HERE / "network_traffic.py")
service = sys.modules["traffic_service"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service)

loader = importlib.machinery.SourceFileLoader("demo_network", str(HERE / "network"))
network = importlib.util.module_from_spec(importlib.util.spec_from_loader("demo_network", loader))
loader.exec_module(network)

TEMPLATE = "<$kind|$error|$text|$calls/$budget>"
LINE = "The band plays on."


class RequestPageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        template = Path(self.dir.name, "page.html")
        template.write_text(TEMPLATE)
        patch = mock.patch.object(request_ui, "PAGE", template)
        patch.start()
        self.addCleanup(patch.stop)

        self.activity = Path(self.dir.name, "activity.jsonl")
        self.traffic = service.Traffic({
            "activity": str(self.activity), "max_calls": 3, "every_s": 1, "model": "a-model",
            "tickets": {"Subtitles": [], "Clips": []}, "payers": {"Subtitles": "0xa", "Clips": "0xb"},
        }, None, None, None, mock.Mock(**{"seen.return_value": [{"app": "chat"}]}))
        self.traffic.node_for = lambda app: {"name": "Test", "node": "0xc", "app": app, "url": ""}
        self.traffic.classify = mock.AsyncMock(return_value=(200, "music"))
        self.traffic.ask = mock.AsyncMock(return_value=(200, "done", None))
        self.client = TestClient(TestServer(service.service(self.traffic)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.origin = str(self.client.make_url("")).rstrip("/")

    async def send(self, fields, **headers):
        answer = await self.client.post("/send", data=fields, headers=headers, allow_redirects=False)
        return answer, await answer.text()

    def records(self):
        return [json.loads(x) for x in self.activity.read_text().splitlines()] if self.activity.exists() else []

    async def test_each_kind_opens_with_an_example(self):
        for path, kind, text in (("/", "classification", service.SUBTITLES[0]),
                                 ("/?kind=hello", "hello", service.NAMES[0]),
                                 ("/?kind=frame", "frame", service.SUBTITLES[0]),
                                 ("/?kind=metadata", "metadata", service.SUBTITLES[0]),
                                 ("/?kind=%3Cscript%3E", "classification", service.SUBTITLES[0])):
            answer = await self.client.get(path)
            self.assertEqual((answer.status, await answer.text()), (200, f"<{kind}||{text}|0/3>"))
            self.assertNotIn("Access-Control-Allow-Origin", answer.headers)

    async def test_the_real_page_takes_every_value(self):
        page = HERE / "request.html"
        if not page.exists():
            self.skipTest("request.html is not written yet")
        with mock.patch.object(request_ui, "PAGE", page):
            answer = await self.client.get("/?kind=hello")
            text = await answer.text()
        self.assertEqual(answer.status, 200)
        self.assertIn(service.NAMES[0], text)
        for name in ("$kind", "$error", "$text", "$calls", "$budget"):
            self.assertNotIn(name, text)

    async def test_the_pages_explorer_is_the_configured_one(self):
        self.traffic.config["explorer_port"] = 29720
        async with TestClient(TestServer(service.service(self.traffic))) as client:
            with mock.patch.object(request_ui, "PAGE", HERE / "request.html"):
                page = await client.get("/")
                text = await page.text()
            sent = await client.post("/send", data={"kind": "hello", "text": LINE}, allow_redirects=False)
        self.assertIn('href="http://127.0.0.1:29720/activity"', text)
        self.assertNotIn("18787", text)
        self.assertTrue(page.headers["Content-Security-Policy"].endswith("form-action 'self' http://127.0.0.1:29720"))
        self.assertEqual(sent.headers["Location"], f"http://127.0.0.1:29720/activity?id={self.records()[0]['id']}")

    async def test_a_sent_form_is_one_call_and_opens_its_record(self):
        for n, (fields, shown) in enumerate((
                ({"kind": "classification", "text": "One\r\ntwo"}, "One\ntwo"),
                ({"kind": "frame", "clip": "orbit", "at_ms": "7999", "text": "unused"}, "Frame of orbit at 8.00 s"),
                ({"kind": "metadata", "clip": "sunrise", "at_ms": "4000"}, "Details of the clip sunrise")), 1):
            answer, _ = await self.send(fields, Origin=self.origin)
            records = self.records()
            self.assertEqual((answer.status, len(records), records[-1]["input"]), (303, n, shown))
            self.assertEqual(answer.headers["Location"], f"http://127.0.0.1:18787/activity?id={records[-1]['id']}")
        self.assertEqual((self.traffic.classify.await_count, self.traffic.ask.await_count), (1, 2))

    async def test_a_frame_time_left_out_is_the_middle(self):
        await self.send({"kind": "frame", "clip": "orbit"})
        self.assertEqual(self.traffic.ask.await_args.args[2]["at_ms"], 4000)

    async def test_a_failed_job_still_opens_its_record_and_is_not_retried(self):
        self.traffic.classify.side_effect = OSError("no route")
        answer, _ = await self.send({"kind": "classification", "text": LINE})
        self.assertEqual((answer.status, self.records()[0]["status"]), (303, 502))
        self.assertEqual(self.traffic.classify.await_count, 1)

    async def test_the_returned_id_cannot_change_the_address(self):
        self.traffic.call = mock.AsyncMock(return_value={"id": "//x.test/?a=1&b#\r\nc"})
        answer, _ = await self.send({"kind": "hello", "text": LINE})
        self.assertEqual(answer.headers["Location"],
                         "http://127.0.0.1:18787/activity?id=%2F%2Fx.test%2F%3Fa%3D1%26b%23%0D%0Ac")

    async def test_bad_input_sends_nothing(self):
        for fields in ({}, {"kind": "other"}, {"kind": "hello"}, {"kind": "hello", "text": " "},
                       {"kind": "classification", "text": "x" * 301}, {"kind": "frame", "clip": "../etc/passwd"},
                       *({"kind": "frame", "clip": "orbit", "at_ms": at} for at in ("8000", "-1", "1.5", "", "٣")),
                       {"kind": "metadata"}):
            answer, text = await self.send(fields)
            self.assertEqual(answer.status, 400, fields)
            self.assertIn("|Check the form: ", text)
        for data, kind, status in ((b"kind=hello&text=" + b"x" * 20000, "application/x-www-form-urlencoded", 413),
                                   (b"kind=hello&text=hi", "application/x-www-form-urlencoded; charset=nope", 400),
                                   (b"kind=hello&text=\xff", "application/x-www-form-urlencoded", 400),
                                   (b'{"kind":"hello","text":"hi"}', "application/json", 400)):
            answer, _ = await self.send(data, **{"Content-Type": kind})
            self.assertEqual(answer.status, status, kind)
        upload = FormData({"kind": "hello"})
        upload.add_field("text", b"hi", filename="x")
        self.assertEqual((await self.send(upload))[0].status, 400)
        self.assertEqual((self.traffic.calls, self.records()), (0, []))

    async def test_a_refused_text_comes_back_escaped(self):
        typed = '</textarea><script>"$calls' + "x" * 300
        _, text = await self.send({"kind": "hello", "text": typed})
        self.assertIn("|&lt;/textarea&gt;&lt;script&gt;&quot;$callsxxx", text)

    async def test_no_node_and_no_budget_are_said_plainly(self):
        fields = {"kind": "classification", "text": LINE}
        with mock.patch.object(self.traffic, "node_for", lambda app: None):
            answer, text = await self.send(fields)
        self.assertEqual(answer.status, 503)
        self.assertIn(f"<classification|No node offers this job right now. Nothing was sent. Try again in a moment.|{LINE}|0/3>", text)
        self.traffic.calls = 3
        answer, text = await self.send(fields)
        self.assertEqual(answer.status, 409)
        self.assertIn("budget of calls is spent", text)
        self.assertEqual(self.records(), [])

    async def test_a_restart_keeps_the_calls_already_counted(self):
        await self.send({"kind": "hello", "text": LINE})
        again = service.Traffic(self.traffic.config, None, None, None, None)
        self.assertEqual((again.calls, again.config["max_calls"]), (1, 3))

    async def test_a_restart_counts_only_its_own_payers(self):
        await self.send({"kind": "hello", "text": LINE})  # paid by Clips, 0xb
        ours, theirs = json.dumps({"payer": "0xA"}), json.dumps({"payer": "0xd", "source": "api"})
        with open(self.activity, "a") as out:
            out.write("\n".join([ours, theirs, theirs, theirs]) + "\n")
        again = service.Traffic(self.traffic.config, None, None, None, None)
        self.assertEqual(again.calls, 2)
        again.node_for, again.ask = self.traffic.node_for, self.traffic.ask
        await again.call({"kind": "hello", "text": LINE}, "form")
        self.assertEqual((again.calls, len(self.records())), (3, 6))
        with self.assertRaisesRegex(service.BadCall, "budget of calls is spent"):
            await again.call({"kind": "hello", "text": LINE}, "form")

    async def test_a_line_that_cannot_be_read_still_counts(self):
        with open(self.activity, "a") as out:
            out.write('{"payer": "0xd"}\n\n{"payer": "0xd", "sta\n[1]\n{"payer": null}\n{"kind": "hello"}\n')
        self.assertEqual(service.Traffic(self.traffic.config, None, None, None, None).calls, 5)

    async def test_an_unexpected_failure_shows_no_internals(self):
        self.traffic.call = mock.AsyncMock(side_effect=OSError("/secret/path"))
        with mock.patch("builtins.print"):
            answer, text = await self.send({"kind": "hello", "text": LINE})
        self.assertEqual((answer.status, self.traffic.call.await_count), (500, 1))
        self.assertNotIn("secret", text)

    async def test_other_sites_and_hosts_are_refused_on_every_route(self):
        job = {"kind": "hello", "text": LINE}
        for headers in ({"Origin": "http://evil.test"}, {"Origin": "null"}, {"Origin": "http://127.0.0.1:18787"},
                        {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
                        {"Host": "evil.test", "Origin": "http://evil.test"}, {"Host": "127.0.0.1.evil.test"}):
            for path, body in (("/send", {"data": job}), ("/call", {"json": job})):
                answer = await self.client.post(path, headers=headers, allow_redirects=False, **body)
                self.assertEqual(answer.status, 403, (path, headers))
                self.assertNotIn("Access-Control-Allow-Origin", answer.headers)
        for path in ("/", "/status"):
            self.assertEqual((await self.client.get(path, headers={"Host": "evil.test"})).status, 403)
        self.assertEqual(self.traffic.calls, 0)

    async def test_programs_still_use_call_and_status(self):
        answer = await self.client.post("/call", json={"kind": "hello", "text": LINE})
        self.assertEqual((answer.status, (await answer.json())["output"]), (200, "done"))
        self.assertEqual(self.traffic.ask.await_args.args[1:], ("hello", {"name": LINE}))
        self.assertEqual((await (await self.client.get("/status")).json())["calls"], 1)

    async def test_a_record_says_where_its_job_came_from(self):
        claimed = {"source": "form", "via": "x", "worker": "x"}  # a caller's word for it counts for nothing
        await self.client.post("/call", json={"kind": "classification", "text": LINE, **claimed})
        await self.send({"kind": "metadata", "clip": "orbit", **claimed, "source": "api"})
        self.traffic.config |= {"max_calls": 6, "every_s": 0}
        with mock.patch("builtins.print"):
            await self.traffic.keep_going()
        self.assertEqual([(r["kind"], r["source"], r["via"], r["worker"]) for r in self.records()], [
            ("classification", "api", "Inference Gateway", "a-model"),
            ("metadata", "form", "Builder Core", "FFprobe"),
            ("classification", "script", "Inference Gateway", "a-model"),
            ("frame", "script", "Builder Core", "FFmpeg"),
            ("hello", "script", "Builder Core", "hello-world"),
            ("metadata", "script", "Builder Core", "FFprobe")])

    async def test_a_failed_job_names_no_worker(self):
        self.traffic.ask.return_value = (503, "error: busy", None)
        await self.send({"kind": "hello", "text": LINE})
        self.traffic.classify.side_effect = OSError("no route")
        await self.send({"kind": "classification", "text": LINE})
        self.assertEqual([(r["status"], r["via"], "worker" in r) for r in self.records()],
                         [(503, "Builder Core", False), (502, "Inference Gateway", False)])

    async def test_status_names_the_jobs_a_node_offers_now(self):
        async def offered():
            return (await (await self.client.get("/status")).json())["offered"]
        self.assertEqual(await offered(), ["classification", "frame", "metadata", "hello"])
        self.traffic.gateway.seen.return_value = None  # the gateway has not found the node yet
        self.assertEqual(await offered(), ["frame", "metadata", "hello"])
        with mock.patch.object(self.traffic, "node_for", lambda app: {"app": app} if app == "hello-world" else None):
            self.assertEqual(await offered(), ["hello"])


class StartTests(unittest.TestCase):
    """demo/network, with no service started and nothing asked of a port."""

    def start(self, statuses, explorer=200):
        clock, seen = [0.0], iter(statuses)
        nodes = {"nodes": [{"name": n} for n in network.NODES]}

        def ask(port, path, body=None, timeout=5):
            if port == network.EXPLORER_PORT:
                return explorer, {}
            return (200, nodes) if path == "/network.json" else (200, next(seen, statuses[-1]))

        said = io.StringIO()
        with tempfile.TemporaryDirectory() as state, mock.patch.multiple(
                network, STATE=Path(state), ask=ask, use_tools=mock.DEFAULT, service=mock.DEFAULT,
                systemctl=mock.Mock(return_value=mock.Mock(stdout="active"))), \
                mock.patch.object(network.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(network.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s)), \
                contextlib.redirect_stdout(said):
            code = network.start(mock.Mock(remote="", hub_only=False, every=15, calls=9))
        return code, said.getvalue(), clock[0]

    def test_start_waits_until_every_job_has_a_node(self):
        every = list(network.KINDS)
        code, said, waited = self.start([{"offered": []}, {"offered": every[:3]}, {"offered": every}])
        self.assertEqual((code, waited), (0, 6))
        self.assertIn(f"http://127.0.0.1:{network.PORTS['traffic']}/\n", said)
        self.assertIn("http://127.0.0.1:18787/\n", said)

    def test_start_gives_up_and_says_what_is_missing(self):
        code, said, waited = self.start([{"offered": ["classification", "hello"]}])
        self.assertEqual((code, waited), (1, 1800))
        self.assertIn("a node for frame, metadata;", said)

    def test_start_reads_a_service_that_names_no_jobs(self):
        self.assertEqual(self.start([{"calls": 0}])[0], 0)

    def test_an_explorer_that_never_answers_is_not_given_as_working(self):
        code, said, waited = self.start([{"offered": list(network.KINDS)}], explorer=None)
        self.assertEqual((code, waited), (0, 180))
        self.assertNotIn(":18787", said)

    def test_the_kinds_are_the_services(self):
        self.assertEqual(set(network.KINDS), set(service.APP_OF))

    def test_the_explorer_of_a_running_hub_gets_the_senders_port(self):
        with tempfile.TemporaryDirectory() as state, mock.patch.multiple(
                network, STATE=Path(state), build=mock.DEFAULT, service=mock.DEFAULT, tell=mock.DEFAULT) as fake, \
                mock.patch.object(network.subprocess, "run", return_value=mock.Mock(stderr="  -activity string")), \
                mock.patch.object(network.c, "RUN", None):
            Path(state, "hub").mkdir()
            Path(state, "hub", "explorer.json").write_text('["--activity", "a.jsonl"]')  # as an older start wrote it
            network.start_explorer()
        self.assertEqual(fake["service"].call_args.args[1][1:],
                         ["--activity", "a.jsonl", "--sender-port", str(network.PORTS["traffic"])])


if __name__ == "__main__":
    unittest.main()
