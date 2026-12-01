"""A live run's setup, said as it goes: from its first line to its first
round, no stretch passes a minute without a line. simulator/run uses it while
it fetches and builds the upstream parts, before it starts again in their
environment, and live.py while it starts the world."""
from __future__ import annotations

import threading
import time

PROGRESS_EVERY = 30  # seconds: how often a long setup stage says how far it has got


class Setup:
    """Whenever setup has said nothing for `every` seconds, a line that names
    the stage under way and how long it has taken. Several stages can take a
    minute or more (a first build, the keys, the deployment, starting the
    nodes and the apps, the waits). A stage named None says its own count
    (live.py's funding)."""

    def __init__(self, say, every: float, what: str | None = None):
        self.told, self.every, self.cond = say, every, threading.Condition()
        self.last = self.since = time.monotonic()
        self.what = what
        self.over = False

    def say(self, line: str) -> None:
        with self.cond:
            self.last = time.monotonic()
        self.told(line)

    def now(self, what: str | None) -> None:
        with self.cond:
            self.what, self.since = what, time.monotonic()
            self.cond.notify()

    def step(self, line: str) -> None:
        """A line that begins a stage, which the stage's later lines name."""
        self.now(line.strip())
        self.say(line)

    def __enter__(self):
        def tell():
            while True:
                with self.cond:
                    while not self.over and (self.what is None or time.monotonic() - self.last < self.every):
                        self.cond.wait(None if self.what is None else self.every - (time.monotonic() - self.last))
                    if self.over:
                        return
                    line = f"  setup: {self.what}, {time.monotonic() - self.since:.0f} s so far"
                self.say(line)
        self.teller = threading.Thread(target=tell, daemon=True)
        self.teller.start()
        return self

    def __exit__(self, *_):
        with self.cond:
            self.over = True
            self.cond.notify()
        self.teller.join()
