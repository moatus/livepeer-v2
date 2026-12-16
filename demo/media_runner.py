#!/usr/bin/env python3
"""A small CPU media worker: one short HTTP request, one finished media job.

    python3 demo/media_runner.py --port PORT

At startup it renders three original eight-second clips (a sunrise, a ringed
planet with its moon, and a moving test pattern) and encodes them as H.264.
It listens on 127.0.0.1 once they are ready. Each job then runs ffmpeg or
ffprobe on one of those files; nothing is answered from memory.

    GET  /health  -> {"status": "ok", ...}
    POST /        <- {"operation": "frame" | "metadata",
                      "clip": "test-pattern" | "sunrise" | "orbit",
                      "at_ms": 0..7999}    (0 when left out)
                  -> {"result", "width", "height", "duration_ms"}, and for a
                     frame "image", a base64 JPEG with no data-URL prefix

`duration_ms` is the clip's length. POST takes a job on any path, so a proxy
may forward its own. A refusal is {"error": "..."}: 400 a bad request, 413
too large, 503 busy, 504 a job that ran out of time, 500 a job that failed.

It needs ffmpeg, ffprobe and numpy, and no network or GPU. A caller picks a
clip by name and can pass no path, URL or command.
"""
import argparse
import base64
import json
import math
import signal
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

W, H, FPS, SECONDS = 640, 360, 24, 8
FRAMES, DURATION_MS = FPS * SECONDS, SECONDS * 1000
JPEG_W, JPEG_H, JPEG_MAX = 384, 216, 48 * 1024
BODY_MAX = 4096
JOB_TIMEOUT = 10     # seconds one ffmpeg or ffprobe may run
SOCKET_TIMEOUT = 10  # seconds to wait on a silent client
JOBS_AT_ONCE = 4
QUEUE_WAIT = 5       # seconds a job waits for a free slot before a 503

Y, X = np.mgrid[0:H, 0:W].astype(np.float32)


# Drawing helpers. Colours are float RGB, 0 to 255.

def rgb(*c):
    return np.array(c, np.float32)


def step(lo, hi, v):
    """0 below lo, 1 above hi, smooth between."""
    v = np.clip((v - lo) / (hi - lo), 0, 1)
    return v * v * (3 - 2 * v)


def over(img, colour, alpha):
    return img + (colour - img) * alpha[..., None]


def noise(seed, shape, slope, stretch=1.0):
    """Cloud-like noise from 0 to 1 that wraps at every edge."""
    spectrum = np.fft.fft2(np.random.default_rng(seed).standard_normal(shape))
    fy = np.fft.fftfreq(shape[0])[:, None] * shape[0]
    fx = np.fft.fftfreq(shape[1])[None, :] * shape[0] * stretch
    f = np.hypot(fx, fy)
    f[0, 0] = np.inf
    n = np.fft.ifft2(spectrum / f ** slope).real
    lo, hi = np.percentile(n, (1, 99))
    return np.clip((n - lo) / (hi - lo), 0, 1).astype(np.float32)


def stars(seed, count, floor=H):
    """Star brightness over the frame, and each pixel's twinkle phase."""
    rng = np.random.default_rng(seed)
    light, phase = np.zeros((H, W), np.float32), np.zeros((H, W), np.float32)
    for _ in range(count):
        x, y = rng.integers(2, W - 2), rng.integers(2, floor - 2)
        size = rng.random() ** 5
        patch = np.s_[y - 2:y + 3, x - 2:x + 3]
        d2 = (X[patch] - x) ** 2 + (Y[patch] - y) ** 2
        light[patch] += (0.35 + size) * np.exp(-d2 / (0.35 + 0.9 * size))
        phase[patch] = rng.random() * 2 * math.pi
    return np.minimum(light, 1.2), phase


# Each clip is a function that does its fixed work once and returns
# draw(t), the picture at t from 0 (first frame) towards 1 (the end).

def sunrise():
    horizon = 232
    cloud = noise(11, (H, W * 2), 1.7, stretch=3.2)
    star, phase = stars(12, 170, horizon)
    ripple = noise(13, (H, W), 1.1, stretch=5.0) - 0.5
    ridges = []
    for seed, base, height, colour in ((21, 26, 44, (112, 70, 118)),
                                       (22, 10, 42, (66, 42, 88)),
                                       (23, -8, 36, (28, 22, 50))):
        line = noise(seed, (1, W * 2), 1.45)[0, :W]
        ridges.append((horizon - base - height * line, rgb(*colour)))
    # Sky at the top, the middle and the horizon: night, first light, day.
    keys = np.array([[(8, 10, 38), (38, 24, 78), (120, 48, 100)],
                     [(34, 38, 108), (172, 70, 118), (255, 122, 72)],
                     [(58, 118, 190), (246, 168, 130), (255, 214, 128)]], np.float32)
    birds = [(0, 0), (-17, 9), (-35, 17), (16, 11), (33, 21)]

    def draw(t):
        now = [np.interp(t, (0, 0.45, 1), keys[:, band, c]) for band in range(3) for c in range(3)]
        now = np.array(now, np.float32).reshape(3, 3)
        up = np.clip(Y / horizon, 0, 1)
        img = np.stack([np.interp(up, (0, 0.58, 1), now[:, c]) for c in range(3)], -1).astype(np.float32)
        sx, sy = 372, horizon + 14 - 148 * float(step(0, 1, np.float32(t * 0.94 + 0.06)))
        dx, dy = X - sx, Y - sy
        d = np.hypot(dx, dy)
        dawn = float(step(0.02, 0.6, t))

        img += (star * (0.75 + 0.25 * np.sin(phase + t * 40)) * (1 - step(0.15, 0.5, t)) * 230)[..., None]
        angle = np.arctan2(dy, dx)
        rays = (0.5 + 0.3 * np.sin(angle * 11 + t * 2.2) + 0.2 * np.sin(angle * 19 - t * 3.1)) ** 2
        img += rgb(255, 176, 92) * (dawn * ((0.62 - 0.30 * t) * np.exp(-d / 85) + 0.36 * rays * np.exp(-d / 190)))[..., None]
        puff = step(0.50, 0.92, np.roll(cloud, int(-t * 70), 1)[:, :W]) * step(8, 70, Y) * (1 - 0.55 * up)
        lit = now[2] * 0.75 + rgb(255, 150, 120) * 0.35
        img = over(img, lit + (np.exp(-d / 130) * 90 * dawn)[..., None], puff * 0.8)
        img = np.minimum(over(img, rgb(255, 250, 222), 1 - step(29, 31.5, d)), 255)

        for depth, (line, colour) in enumerate(ridges):
            haze = colour * (0.55 + 0.45 * dawn) + now[2] * dawn * (0.30 - 0.12 * depth)
            img = over(img, haze, step(-0.8, 0.8, Y - line[None, :]))
        for i, (bx, by) in enumerate(birds):
            cx, cy = 96 + bx + t * 250, 92 + by - t * 26
            wing = np.abs(X - cx)
            lift = 0.55 + 0.35 * math.sin(t * 75 + i * 1.3)
            shape = np.abs(Y - cy + wing * lift - wing * wing * 0.055)
            img = over(img, rgb(30, 20, 44), (1 - step(0.5, 1.5, shape)) * (1 - step(6.5, 8, wing)) * dawn)

        # The lake mirrors what is above it, broken by ripples that grow
        # towards the viewer, with the sun's glitter down the middle.
        rows = np.arange(horizon, H)
        depth = (rows - horizon + 1)[:, None] / (H - horizon)
        wave = np.roll(ripple, (int(t * 60), int(t * 22)), (0, 1))[horizon:]
        src_y = np.clip(2 * horizon - rows[:, None] - 1 + wave * 60 * depth, 0, horizon - 1).astype(int)
        src_x = np.clip(X[horizon:] + wave * 26 * depth, 0, W - 1).astype(int)
        lake = img[src_y, src_x] * rgb(0.82, 0.70, 0.64) + rgb(10, 18, 48) * 0.28
        height = max(0.0, (horizon - sy) / 134)
        glint = np.exp(-(dx[horizon:] / (16 + 62 * depth)) ** 2) * step(0.04, 0.28, wave) \
            * step(0.12, 0.45, depth) * min(1, height * 1.6)
        img[horizon:] = lake + rgb(255, 206, 130) * (glint * 0.85)[..., None]
        return img
    return draw


def orbit():
    cx, cy, radius = 306.0, 184.0, 92.0
    sun = np.array([0.62, -0.42, 0.66], np.float32)
    sun /= np.linalg.norm(sun)
    star, phase = stars(31, 420)
    gas, dust = noise(32, (H, W), 1.9), noise(33, (H, W), 1.6)
    space = rgb(5, 6, 18) + rgb(84, 30, 120) * (gas ** 2.2 * 0.75)[..., None] \
        + rgb(10, 84, 120) * (dust ** 3 * 0.65)[..., None]
    size = 512
    land, cover = noise(34, (size, size * 2), 1.75, 2), noise(35, (size, size * 2), 1.5, 2.6)
    towns = np.random.default_rng(36).random((size, size * 2)) > 0.965
    grooves = noise(37, (1, 400), 0.75)[0]

    dx, dy = (X - cx) / radius, (Y - cy) / radius
    r = np.hypot(dx, dy)
    nz = np.sqrt(np.clip(1 - r * r, 0, 1))
    light = dx * sun[0] + dy * sun[1] + nz * sun[2]
    day = step(-0.12, 0.45, light)
    # The globe leans with the ring. Map each visible point to the texture.
    roll, tilt = math.radians(-17), math.radians(19)
    u, v = dx * math.cos(roll) + dy * math.sin(roll), -dx * math.sin(roll) + dy * math.cos(roll)
    gy, gz = v * math.cos(tilt) - nz * math.sin(tilt), v * math.sin(tilt) + nz * math.cos(tilt)
    row = ((np.arcsin(np.clip(gy, -1, 1)) / math.pi + 0.5) * (size - 1)).astype(int)
    turn = np.arctan2(u, gz) / (2 * math.pi)
    ice = step(0.80, 0.93, np.abs(gy) + (land[row, 0] - 0.5) * 0.1)

    # The ring lies in the globe's equator. Its near half passes in front.
    ring_y = v / math.sin(tilt)
    ring_r = np.hypot(u, ring_y)
    band = grooves[np.clip((ring_r - 1.35) * 400, 0, 399).astype(int)]
    ring = step(1.36, 1.39, ring_r) * (1 - step(2.16, 2.20, ring_r)) * (0.30 + 0.70 * band)
    ring *= 1 - 0.92 * step(1.80, 1.82, ring_r) * (1 - step(1.87, 1.89, ring_r))
    p = np.stack([dx, dy, ring_y * math.cos(tilt)], -1)
    along = p @ sun
    shade = (along < 0) * (1 - step(0.93, 1.03, np.linalg.norm(p - along[..., None] * sun, axis=-1)))
    ring_rgb = (rgb(255, 206, 150) + (rgb(255, 122, 112) - rgb(255, 206, 150))
                * step(1.4, 2.15, ring_r)[..., None]) * (1 - 0.88 * shade)[..., None]

    def moon_at(a):
        """Centre, in pixels, and whether it is on the near side."""
        mu, mv = 2.72 * math.cos(a), 2.72 * math.sin(a) * math.sin(tilt)
        return (cx + radius * (mu * math.cos(roll) - mv * math.sin(roll)),
                cy + radius * (mu * math.sin(roll) + mv * math.cos(roll)), math.sin(a) > 0)

    def moon(img, a, near):
        for k in range(70, 0, -1):
            x, y, front = moon_at(a - k * 0.011)
            if front != near:
                continue
            x0, y0 = int(x) - 4, int(y) - 4
            if not (0 <= x0 < W - 9 and 0 <= y0 < H - 9):
                continue
            box = np.s_[y0:y0 + 9, x0:x0 + 9]
            spot = np.exp(-((X[box] - x) ** 2 + (Y[box] - y) ** 2) / 2.2)
            img[box] += rgb(90, 210, 255) * (spot * 0.34 * (1 - k / 70) ** 1.6)[..., None]
        x, y, front = moon_at(a)
        if front != near:
            return img
        size_px = 13.0 + 2.5 * math.sin(a)
        mx, my = (X - x) / size_px, (Y - y) / size_px
        m = np.hypot(mx, my)
        lit = mx * sun[0] + my * sun[1] + np.sqrt(np.clip(1 - m * m, 0, 1)) * sun[2]
        rock = 0.72 + 0.45 * dust[np.clip(my * 40 + 180, 0, H - 1).astype(int), np.clip(mx * 40 + 320, 0, W - 1).astype(int)]
        return over(img, rgb(226, 222, 236) * (np.clip(lit, 0.05, 1) * rock)[..., None], 1 - step(0.93, 1.05, m))

    def draw(t):
        img = space + (star * (0.8 + 0.2 * np.sin(phase + t * 30)) * 235)[..., None]
        a = 2 * math.pi * t - 0.9
        img = moon(img, a, near=False)
        far = ring_y < 0
        img = over(img, ring_rgb, ring * far * 0.92)
        halo = np.exp(-np.clip(r - 1, 0, None) * 13) * (0.10 + 0.90 * step(-0.5, 0.8, dx * sun[0] + dy * sun[1]))
        img = img + rgb(70, 170, 255) * (halo * (r > 0.98) * 0.85)[..., None]

        col = ((turn + t * 0.38) * size * 2).astype(int) % (size * 2)
        col_cloud = ((turn + t * 0.46) * size * 2).astype(int) % (size * 2)
        high = land[row, col]
        sea = rgb(6, 46, 112) + rgb(10, 120, 150) * step(0.30, 0.56, high)[..., None]
        ground = rgb(38, 138, 92) + rgb(190, 74, 10) * step(0.60, 0.90, high)[..., None]
        shore = step(0.55, 0.57, high)
        globe = over(over(sea, ground, shore), rgb(236, 246, 255), ice)
        shine = np.clip(light, 0, 1) ** 22 * (1 - shore) * 120
        globe = over(globe + shine[..., None], rgb(255, 255, 255), step(0.56, 0.88, cover[row, col_cloud]) * 0.85)
        globe = globe * (0.035 + 1.05 * day)[..., None]
        globe += rgb(255, 190, 90) * (towns[row, col] * shore * (1 - day) ** 3 * (1 - ice) * 0.95)[..., None]
        globe += rgb(80, 180, 255) * ((1 - nz) ** 3 * (0.12 + 0.88 * day))[..., None]
        img = over(img, globe, 1 - step(0.992, 1.008, r))
        img = over(img, ring_rgb, ring * ~far * 0.92)
        return moon(img, a, near=True)
    return draw


SEGMENTS = ("abcdef", "bc", "abged", "abgcd", "fgbc", "afgcd", "afgedc", "abc", "abcdefg", "abcdfg")


def digits(img, text, x, y, colour, w=15, h=27, thick=4):
    """Seven-segment figures, so that no font is needed."""
    half = h // 2
    bars = {"a": (0, 0, w, thick), "g": (0, half - thick // 2, w, thick), "d": (0, h - thick, w, thick),
            "f": (0, 0, thick, half), "b": (w - thick, 0, thick, half),
            "e": (0, half, thick, h - half), "c": (w - thick, half, thick, h - half)}
    for ch in text:
        if ch == ":":
            for dot in (h // 3 - 2, 2 * h // 3 - 1):
                img[y + dot:y + dot + thick, x:x + thick] = colour
            x += thick + 7
            continue
        for name in SEGMENTS[int(ch)]:
            bx, by, bw, bh = bars[name]
            img[y + by:y + by + bh, x + bx:x + bx + bw] = colour
        x += w + 6


def test_pattern():
    base = np.empty((H, W, 3), np.float32)
    base[:] = rgb(16, 18, 30)
    base[(Y % 40 < 1) | (X % 40 < 1)] = rgb(44, 50, 76)
    bars = [(240, 240, 236), (255, 214, 10), (0, 212, 232), (24, 200, 100),
            (232, 40, 170), (240, 52, 48), (38, 70, 232)]
    for i, colour in enumerate(bars):
        base[28:232, 40 + i * 80:120 + i * 80] = colour
    for i in range(14):
        base[244:262, 40 + i * 40:80 + i * 40] = i * 255 / 13
    ramp = (X[0] - 40) / 560
    hues = np.stack([np.clip(np.abs((ramp * 6 + k) % 6 - 3) - 1, 0, 1) for k in (0, 4, 2)], -1) * 255
    base[262:272, 40:600] = hues[40:600]
    cx, cy = 320, 130
    d, angle = np.hypot(X - cx, Y - cy), np.arctan2(Y - cy, X - cx)

    def draw(t):
        second = t * SECONDS
        img = over(base, rgb(12, 13, 24), 1 - step(92, 93.5, d))
        wheel = (angle / (2 * math.pi) + t * 2) * 6
        colour = np.stack([np.clip(np.abs((wheel + k) % 6 - 3) - 1, 0, 1) for k in (0, 4, 2)], -1) * 255
        img = over(img, colour, step(74, 75.5, d) * (1 - step(86, 87.5, d)))
        # Two turning star fans cross and make a moving moire.
        fan = np.sin(angle * 18 + second * 1.6) * np.sin(angle * 18 - second * 1.6 + d * 0.09)
        img = over(img, rgb(244, 246, 255), step(-0.12, 0.12, fan) * (1 - step(66, 67.5, d)) * step(21, 22.5, d))
        # The hand goes round once a second, trailing light.
        behind = (second * 2 * math.pi - math.pi / 2 - angle) % (2 * math.pi)
        img = over(img, rgb(255, 64, 88), np.exp(-behind * 2.2) * (1 - step(66, 67.5, d)) * 0.95)
        img = over(img, rgb(12, 13, 24), 1 - step(21, 22.5, d))
        img = over(img, rgb(255, 214, 10), 1 - step(9 + 5 * (1 - second % 1), 10.5 + 5 * (1 - second % 1), d))
        # A marker that sweeps there and back, over the clip's progress.
        img[322:328, 40:600] = rgb(44, 50, 76)
        img[322:328, 40:40 + int(560 * t)] = rgb(0, 212, 232)
        px = 60 + 520 * (0.5 - 0.5 * math.cos(second * math.pi / 2))
        img = over(img, rgb(255, 255, 255), 1 - step(9, 10.5, np.hypot(X - px, Y - 325)))
        frame = round(t * FRAMES)
        digits(img, f"00:{frame // FPS:02d}:{frame % FPS:02d}", 252, 284, rgb(255, 255, 255))
        return img
    return draw


CLIPS = {"test-pattern": test_pattern, "sunrise": sunrise, "orbit": orbit}


def render(name, path):
    """Draw every frame of a clip and encode it as H.264."""
    draw = CLIPS[name]()
    encoder = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-threads", "2",
         "-g", str(FPS), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)],
        stdin=subprocess.PIPE)
    with encoder:
        for i in range(FRAMES):
            encoder.stdin.write(np.clip(draw(i / FRAMES), 0, 255).astype(np.uint8).tobytes())
    if encoder.returncode:
        raise RuntimeError(f"ffmpeg could not encode {name}")


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def parse(body):
    try:
        job = json.loads(body)
    except (ValueError, RecursionError):
        raise Refused(400, "the body must be JSON") from None
    if not isinstance(job, dict):
        raise Refused(400, "the body must be a JSON object")
    operation, clip, at_ms = job.get("operation"), job.get("clip"), job.get("at_ms", 0)
    if operation not in ("frame", "metadata"):
        raise Refused(400, "operation must be frame or metadata")
    if not isinstance(clip, str) or clip not in CLIPS:
        raise Refused(400, "clip must be one of " + ", ".join(CLIPS))
    if type(at_ms) is not int or not 0 <= at_ms < DURATION_MS:
        raise Refused(400, f"at_ms must be an integer from 0 to {DURATION_MS - 1}")
    return operation, clip, at_ms


def tool(*command):
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=JOB_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise Refused(504, "the job ran out of time") from None
    if done.returncode or not done.stdout:
        print(f"{command[0]} failed: {done.stderr.decode(errors='replace')[:500]}", file=sys.stderr, flush=True)
        raise Refused(500, "the media job failed")
    return done.stdout


def frame(clip, path, at_ms):
    index = at_ms * FPS // 1000
    # Half a frame early, so that rounding cannot skip the frame wanted.
    jpeg = tool("ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-ss", f"{max(0, index - 0.5) / FPS:.6f}",
                "-i", str(path), "-frames:v", "1", "-vf", f"scale={JPEG_W}:{JPEG_H}:flags=lanczos",
                "-c:v", "mjpeg", "-pix_fmt", "yuvj420p", "-q:v", "3", "-f", "image2pipe", "-")
    if len(jpeg) > JPEG_MAX:
        raise Refused(500, "the frame came out too large")
    return {"result": f"{clip} at {at_ms / 1000:.2f} s: frame {index + 1} of {FRAMES}, "
                      f"{JPEG_W}x{JPEG_H} JPEG, {len(jpeg) / 1024:.1f} KiB",
            "image": base64.b64encode(jpeg).decode(),
            "width": JPEG_W, "height": JPEG_H, "duration_ms": DURATION_MS}


def metadata(clip, path):
    probe = json.loads(tool("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-show_format",
                            "-of", "json", str(path)))
    video, container = probe["streams"][0], probe["format"]
    top, bottom = map(int, video["avg_frame_rate"].split("/"))
    seconds = float(container["duration"])
    return {"result": f"{clip}: {seconds:.1f} s of {video['codec_name'].upper()} {video['profile']} video, "
                      f"{video['width']}x{video['height']} at {top / bottom:g} fps, {video['nb_frames']} frames, "
                      f"{int(container['bit_rate']) / 1e6:.2f} Mbit/s, {int(container['size']) / 1024:.0f} KiB",
            "width": video["width"], "height": video["height"], "duration_ms": round(seconds * 1000)}


class Handler(BaseHTTPRequestHandler):
    timeout = SOCKET_TIMEOUT
    folder = None
    slots = threading.BoundedSemaphore(JOBS_AT_ONCE)

    def reply(self, status, value):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/health":
            return self.reply(404, {"error": "GET /health, or POST a job"})
        self.reply(200, {"status": "ok", "operations": ["frame", "metadata"],
                         "clips": list(CLIPS), "duration_ms": DURATION_MS})

    def do_POST(self):
        try:
            self.reply(200, self.job())
        except Refused as e:
            self.reply(e.status, {"error": str(e)})

    def job(self):
        length = self.headers.get("Content-Length", "")
        if not (length.isascii() and length.isdigit()):
            raise Refused(400, "a Content-Length is required")
        if len(length) > 9 or int(length) > BODY_MAX:
            raise Refused(413, f"the body may be at most {BODY_MAX} bytes")
        operation, clip, at_ms = parse(self.rfile.read(int(length)))
        if not self.slots.acquire(timeout=QUEUE_WAIT):
            raise Refused(503, "busy, try again")
        try:
            path = self.folder / f"{clip}.mp4"
            return frame(clip, path, at_ms) if operation == "frame" else metadata(clip, path)
        finally:
            self.slots.release()


def main():
    parser = argparse.ArgumentParser(description="A small CPU media worker on 127.0.0.1.")
    parser.add_argument("--port", type=int, required=True, help="0 picks a free port")
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with tempfile.TemporaryDirectory(prefix="media-runner-") as folder:
        Handler.folder = Path(folder)
        # Take the port first, so that one in use fails before the rendering.
        ThreadingHTTPServer.request_queue_size = 64
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler, bind_and_activate=False) as server:
            server.server_bind()
            with ThreadPoolExecutor(len(CLIPS)) as pool:
                list(pool.map(lambda name: render(name, Handler.folder / f"{name}.mp4"), CLIPS))
            server.server_activate()
            print(f"media runner ready on http://127.0.0.1:{server.server_address[1]}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
