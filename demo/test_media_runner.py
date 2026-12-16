"""Checks of the media worker, run against the real service.

    python3 demo/test_media_runner.py

It starts the worker on a free port, which takes as long as rendering the
clips does, and sends it real jobs over HTTP.
"""
import base64
import http.client
import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import media_runner

CLIPS = ("test-pattern", "sunrise", "orbit")


class MediaRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runner = Path(__file__).with_name("media_runner.py")
        cls.worker = subprocess.Popen([sys.executable, "-B", str(runner), "--port", "0"],
                                      stdout=subprocess.PIPE, text=True)
        ready = cls.worker.stdout.readline()
        if "ready on http://127.0.0.1:" not in ready:
            raise RuntimeError("the worker did not start")
        cls.port = int(ready.rsplit(":", 1)[1])

    @classmethod
    def tearDownClass(cls):
        cls.worker.terminate()
        cls.worker.wait(10)
        cls.worker.stdout.close()

    def call(self, method, path="/", body=None, headers={}):
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            link.request(method, path, body, headers)
            response = link.getresponse()
            return response.status, json.loads(response.read())
        finally:
            link.close()

    def job(self, path="/", **job):
        return self.call("POST", path, json.dumps(job))

    def pixels(self, answer):
        """The picture as ffmpeg decodes it, which a damaged JPEG fails."""
        jpeg = base64.b64decode(answer["image"], validate=True)
        self.assertLessEqual(len(jpeg), 48 * 1024)
        raw = subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-f", "mjpeg", "-i", "-", "-f", "rawvideo",
                              "-pix_fmt", "rgb24", "-"], input=jpeg, capture_output=True, check=True).stdout
        self.assertEqual(len(raw), answer["width"] * answer["height"] * 3)
        return raw

    def test_health(self):
        status, answer = self.call("GET", "/health")
        self.assertEqual((status, answer["status"], tuple(answer["clips"])), (200, "ok", CLIPS))

    def test_frames_are_real_pictures_that_move(self):
        seen = set()
        for clip in CLIPS:
            for at_ms in (0, 3000, 7999):
                status, answer = self.job(operation="frame", clip=clip, at_ms=at_ms)
                self.assertEqual(status, 200, answer)
                self.assertEqual((answer["width"], answer["height"], answer["duration_ms"]), (384, 216, 8000))
                seen.add(self.pixels(answer))
        self.assertEqual(len(seen), 9)

    def test_a_time_gives_the_frame_on_screen_then(self):
        # At 24 frames a second, frame 25 is on screen from 1000 to 1041 ms.
        images = [self.job(operation="frame", clip="test-pattern", at_ms=ms)[1]["image"]
                  for ms in (999, 1000, 1041, 1042)]
        self.assertEqual(images[1], images[2])
        self.assertEqual(len(set(images)), 3)

    def test_metadata_is_what_the_file_holds(self):
        for clip in CLIPS:
            status, answer = self.job("/app", operation="metadata", clip=clip, at_ms=0)
            self.assertEqual(status, 200, answer)
            self.assertEqual((answer["width"], answer["height"], answer["duration_ms"]), (640, 360, 8000))
            self.assertIn("H264", answer["result"])
            self.assertIn("192 frames", answer["result"])
            self.assertNotIn("image", answer)

    def test_bad_requests_are_refused(self):
        good = {"operation": "frame", "clip": "orbit", "at_ms": 0}
        for wrong in ({"operation": "shell"}, {"operation": []}, {"clip": "../../etc/passwd"}, {"clip": None},
                      {"clip": "http://127.0.0.1/a.mp4"}, {"at_ms": -1}, {"at_ms": 8000}, {"at_ms": "0"},
                      {"at_ms": 1.5}, {"at_ms": True}):
            status, answer = self.job(**{**good, **wrong})
            self.assertEqual(status, 400, wrong)
            self.assertIn("must be", answer["error"])
        for body in ("", "{", "[]", b"\xff\xfe", "[" * 4000):
            self.assertEqual(self.call("POST", "/", body)[0], 400, body)
        self.assertEqual(self.call("POST", "/", "x" * 5000)[0], 413)
        self.assertEqual(self.call("POST", "/", None, {"Content-Length": "-1"})[0], 400)
        self.assertEqual(self.call("GET", "/")[0], 404)

    def test_a_burst_is_served(self):
        with ThreadPoolExecutor(12) as pool:
            answers = list(pool.map(lambda i: self.job(operation="frame", clip="orbit", at_ms=i * 300), range(24)))
        self.assertEqual({status for status, _ in answers}, {200})

    def test_a_job_that_overruns_is_stopped(self):
        with mock.patch.object(media_runner, "JOB_TIMEOUT", 0.2):
            with self.assertRaises(media_runner.Refused) as refused:
                media_runner.tool("sleep", "5")
        self.assertEqual(refused.exception.status, 504)


if __name__ == "__main__":
    unittest.main()
