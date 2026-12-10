import io

import pytest

from conftest import utc
from oncall_handoff.cli import run
from oncall_handoff.schedule import next_boundary, parse_schedule, run_schedule
from oncall_handoff.sources import InputError


def test_parse_schedule_sorts_and_dedupes():
    assert parse_schedule("21:00, 9:00,21:00") == [(9, 0), (21, 0)]


@pytest.mark.parametrize("bad", ["", "9", "24:00", "09:60", "09:00,abc"])
def test_parse_schedule_rejects_bad_input(bad):
    with pytest.raises(InputError):
        parse_schedule(bad)


def test_next_boundary_same_day_next_day_and_strictly_after():
    times = [(9, 0), (21, 0)]
    assert next_boundary(utc(2026, 3, 3, 8, 59), times) == utc(2026, 3, 3, 9)
    assert next_boundary(utc(2026, 3, 3, 9, 0), times) == utc(2026, 3, 3, 21)
    assert next_boundary(utc(2026, 3, 3, 21, 30), times) == utc(2026, 3, 4, 9)
    assert next_boundary(utc(2026, 12, 31, 23, 0), [(9, 0)]) == utc(2027, 1, 1, 9)


class FakeTime:
    def __init__(self, start):
        self.now, self.slept = start, []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        from datetime import timedelta
        self.slept.append(seconds)
        self.now += timedelta(seconds=seconds)


def test_run_schedule_waits_then_runs_each_boundary():
    t, seen = FakeTime(utc(2026, 3, 3, 8, 0)), []
    code = run_schedule([(9, 0), (21, 0)], lambda b: seen.append(b) or 0, max_runs=3, clock=t.clock, sleep=t.sleep)
    assert code == 0
    assert seen == [utc(2026, 3, 3, 9), utc(2026, 3, 3, 21), utc(2026, 3, 4, 9)]
    assert max(t.slept) <= 60.0


def test_run_schedule_continues_after_failure_and_reports_worst_code():
    t, codes = FakeTime(utc(2026, 3, 3, 8, 0)), iter([2, 0])
    logs = []
    code = run_schedule([(9, 0)], lambda b: next(codes), max_runs=2, clock=t.clock, sleep=t.sleep, log=logs.append)
    assert code == 2
    assert any("failed with exit code 2" in m for m in logs)


def cli(*argv, t):
    out, err = io.StringIO(), io.StringIO()
    code = run(list(argv), stdout=out, stderr=err, clock=t.clock, sleep=t.sleep)
    return code, out.getvalue(), err.getvalue()


def test_cli_schedule_writes_a_note_per_shift_change(examples, tmp_path):
    t = FakeTime(utc(2026, 3, 3, 8, 30))
    target = tmp_path / "handoff-%Y%m%d-%H%M.md"
    code, _, err = cli("--input", str(examples), "--since", "24h", "--schedule", "09:00,21:00",
                       "--max-runs", "2", "-o", str(target), t=t)
    assert code == 0
    first, second = tmp_path / "handoff-20260303-0900.md", tmp_path / "handoff-20260303-2100.md"
    assert "Shift window: 2026-03-02 09:00 to 2026-03-03 09:00 UTC" in first.read_text()
    assert "Shift window: 2026-03-02 21:00 to 2026-03-03 21:00 UTC" in second.read_text()
    assert "next handoff at 2026-03-03 09:00 UTC" in err


def test_cli_schedule_argument_errors(examples):
    t = FakeTime(utc(2026, 3, 3, 8))
    for extra in (["--schedule", "25:00"], ["--schedule", "09:00", "--now", "2026-03-03T09:00:00Z"],
                  ["--max-runs", "2"], ["--schedule", "09:00", "--max-runs", "0"]):
        with pytest.raises(SystemExit) as exc:
            cli("--input", str(examples), *extra, t=t)
        assert exc.value.code == 2
