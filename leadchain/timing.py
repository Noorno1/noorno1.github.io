"""U8 (usefulness bench): per-stage timings, printed to stderr and kept in case.meta['timings'][job].

    with timing.Clock(case, "record", limit=config.CRIME_TIME_LIMIT) as clock:
        with clock.stage("search"):
            ...
        if clock.past(0.6):   # most of the limit used: stop fetching new pages
            ...
Timings are meta only: they never change a lead, so a replay's results do not depend on them.
"""
from __future__ import annotations

import sys
import time
from contextlib import contextmanager


class Clock:
    def __init__(self, case, job: str, limit: int | None = None, out=None):
        self.case, self.job, self.limit = case, job, limit
        self.out = out or sys.stderr
        self.start = time.monotonic()
        self._last = self.start
        self.stages: dict[str, float] = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.finish()
        return False

    def elapsed(self) -> float:
        return time.monotonic() - self.start

    def past(self, share: float) -> bool:
        """True once the run has used `share` of its time limit (never with no limit)."""
        return bool(self.limit) and self.elapsed() > share * self.limit

    @contextmanager
    def stage(self, name: str):
        t0 = time.monotonic()
        try:
            yield
        finally:
            dt = time.monotonic() - t0
            self.stages[name] = round(self.stages.get(name, 0.0) + dt, 2)
            print(f"[time] {self.job} · {name}: {dt:.1f}s", file=self.out)

    def mark(self, name: str) -> float:
        """End of a stage: the time since the previous mark (or the start) is booked to `name`."""
        now = time.monotonic()
        dt, self._last = now - self._last, now
        self.stages[name] = round(self.stages.get(name, 0.0) + dt, 2)
        print(f"[time] {self.job} · {name}: {dt:.1f}s", file=self.out)
        return dt

    def finish(self):
        total = round(self.elapsed(), 2)
        rec = {"stages": self.stages, "total_s": total, "limit_s": self.limit,
               "within_limit": (total <= self.limit) if self.limit else None}
        self.case.meta.setdefault("timings", {})[self.job] = rec
        tail = f" (limit {self.limit}s{'' if rec['within_limit'] in (True, None) else ': OVER THE LIMIT'})" \
            if self.limit else ""
        print(f"[time] {self.job} total: {total:.1f}s{tail}", file=self.out)
        return rec
