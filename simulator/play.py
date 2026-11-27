"""The round loop every way of running shares: the file's rounds, then the
drain. In each round every app decides from what it sees and the world does
its acts (strategies.py); the world's read of the round becomes its line of
the record (record.py).
"""
from __future__ import annotations

import record
import scenario
import strategies

QUIET_AFTER = 20  # a longer run prints every tenth of its rounds


class NoDoor(Exception):
    """An act the world running the file has no door for."""


def play(s: scenario.Scenario, world, rec: record.Record, say=print) -> int:
    """The file's rounds, then the drain, in any world: in each round every
    app decides from what it sees and the world does its acts. The last round played."""
    r = 0
    for r in range(1, s.rounds + 1):
        for app in s.apps:
            view = world.view(app.name)
            for act in strategies.decide(app, view, lambda purpose, a=app: s.draw(a.name, r, purpose)):
                done = world.apply(act)
                rec.act(record.job_line(r, act, done["outcome"], done["code"], done["booked_micro_usdc"]))
        for d in s.delegators:
            acts = strategies.delegate(d, world.view(d.name), lambda purpose, n=d.name: s.draw(n, r, purpose))
            if acts:
                raise NoDoor(f"{d.name} acts {acts[0]!r}: this way of running has no door for it yet")
        line = rec.round(r, world.end_round())
        if s.rounds <= QUIET_AFTER or r % (s.rounds // 10) == 0 or r == s.rounds:
            say(f"  round {r} (chain round {line['chain_round']}): {rec.jobs(r)} job(s),"
                f" fees settled {line['fees_micro_usdc']:,} micro-USDC, carried {line['carried_micro_usdc']:,}")
    drained = 0
    while rec.unsettled() and drained < record.DRAIN_ROUNDS:
        drained += 1
        r = s.rounds + drained
        line = rec.round(r, world.end_round())
        say(f"  drain, round {r} (chain round {line['chain_round']}): fees settled {line['fees_micro_usdc']:,},"
            f" carried {line['carried_micro_usdc']:,}")
    return r
