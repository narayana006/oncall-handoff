import io
import urllib.parse

import pytest

from conftest import utc
from oncall_handoff.cli import run
from oncall_handoff.pagerduty import PagerDutyError, build_url, fetch_pages

START, END = utc(2026, 3, 2, 9), utc(2026, 3, 3, 9)


def inc(id, created, status="resolved", **extra):
    return {"id": id, "title": f"alert {id}", "service": {"summary": "api"}, "urgency": "high",
            "status": status, "created_at": created, "html_url": f"https://pd.example/{id}", **extra}


class FakePD:
    """Answers by query string; records every call."""

    def __init__(self, window_pages, open_pages=()):
        self.window_pages, self.open_pages, self.calls = window_pages, list(open_pages), []

    def __call__(self, url, headers):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.calls.append((q, headers))
        if "since" not in q:
            return {"incidents": self.open_pages, "more": False}
        offset = int(q["offset"][0])
        batch = self.window_pages[offset:offset + 2]
        return {"incidents": batch, "more": offset + 2 < len(self.window_pages)}


def test_url_has_window_and_statuses():
    q = urllib.parse.parse_qs(urllib.parse.urlparse(build_url(START, END, ("resolved",))).query)
    assert q["since"] == ["2026-03-02T09:00:00Z"] and q["until"] == ["2026-03-03T09:00:00Z"]
    assert q["statuses[]"] == ["resolved"]


def test_paginates_and_adds_carried_over():
    window = [inc("A", "2026-03-02T10:00:00Z", resolved_at="2026-03-02T10:05:00Z"),
              inc("B", "2026-03-02T11:00:00Z", resolved_at="2026-03-02T11:05:00Z"),
              inc("C", "2026-03-02T12:00:00Z", "acknowledged")]
    old = inc("OLD", "2026-02-28T08:00:00Z", "triggered")
    fake = FakePD(window, [window[2], old])
    pages = fetch_pages(START, END, "tok", fake)
    assert [p.id for p in pages] == ["OLD", "A", "B", "C"]  # C not duplicated
    assert len(fake.calls) == 3  # two window pages + one open-incident query
    assert fake.calls[0][1]["Authorization"] == "Token token=tok"


def test_missing_token_and_bad_reply():
    with pytest.raises(PagerDutyError, match="PAGERDUTY_TOKEN"):
        fetch_pages(START, END, "", FakePD([]))
    with pytest.raises(PagerDutyError, match="incidents"):
        fetch_pages(START, END, "tok", lambda url, headers: {"error": "x"})


def cli(*argv, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    return run(list(argv), stdout=out, stderr=err, **kwargs), out.getvalue(), err.getvalue()


def test_cli_pagerduty_flag():
    fake = FakePD([inc("A", "2026-03-02T10:00:00Z", resolved_at="2026-03-02T10:30:00Z")],
                  [inc("OLD", "2026-02-28T08:00:00Z", "triggered")])
    code, out, _ = cli("--pagerduty", "--now", "2026-03-03T09:00:00Z", pd_transport=fake,
                       env={"PAGERDUTY_TOKEN": "tok"})
    assert code == 0 and "carried over from before this shift" in out and "**1 still open**" in out


def test_cli_pagerduty_errors():
    code, _, err = cli("--pagerduty", pd_transport=FakePD([]), env={})
    assert code == 2 and "PAGERDUTY_TOKEN" in err
    with pytest.raises(SystemExit):
        cli("--pagerduty", "--pages", "x.json")
