"""Run the handoff at fixed shift-change times (UTC)."""

from __future__ import annotations

import re
import time as _time
from datetime import datetime, timedelta, timezone
from typing import Callable

from .sources import InputError

_HHMM = re.compile(r"^(\d{1,2}):(\d{2})$")


def parse_schedule(spec: str) -> list[tuple[int, int]]:
    """Parse "09:00,21:00" into sorted, unique (hour, minute) pairs."""
    times: set[tuple[int, int]] = set()
    for part in spec.split(","):
        part = part.strip()
        m = _HHMM.match(part)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise InputError(f"bad shift-change time {part!r}: use HH:MM (UTC), comma separated, e.g. 09:00,21:00")
        times.add((int(m.group(1)), int(m.group(2))))
    if not times:
        raise InputError("--schedule needs at least one HH:MM time")
    return sorted(times)


def next_boundary(after: datetime, times: list[tuple[int, int]]) -> datetime:
    """The first shift change strictly later than ``after`` (a timezone-aware datetime)."""
    after = after.astimezone(timezone.utc)
    for day in (0, 1):
        base = (after + timedelta(days=day)).replace(hour=0, minute=0, second=0, microsecond=0)
        for hour, minute in times:
            candidate = base.replace(hour=hour, minute=minute)
            if candidate > after:
                return candidate
    raise AssertionError("unreachable: a time list always has a boundary within two days")


def run_schedule(
    times: list[tuple[int, int]],
    job: Callable[[datetime], int],
    *,
    max_runs: int | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    sleep: Callable[[float], None] = _time.sleep,
    log: Callable[[str], None] = lambda _msg: None,
) -> int:
    """Wait for each shift change in turn and call ``job(boundary)``.

    Returns 0 after ``max_runs`` runs (forever if ``max_runs`` is None). A failing
    run is logged and the loop carries on, so one bad API call does not stop the
    schedule; the exit code is the worst code seen.
    """
    worst, done = 0, 0
    while max_runs is None or done < max_runs:
        boundary = next_boundary(clock(), times)
        log(f"next handoff at {boundary:%Y-%m-%d %H:%M} UTC")
        while True:
            remaining = (boundary - clock()).total_seconds()
            if remaining <= 0:
                break
            sleep(min(remaining, 60.0))
        code = job(boundary)
        if code:
            log(f"run for {boundary:%Y-%m-%d %H:%M} UTC failed with exit code {code}; continuing")
        worst = max(worst, code)
        done += 1
    return worst
