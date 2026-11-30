import io
import urllib.parse

import pytest

from conftest import utc
from oncall_handoff.cli import run
from oncall_handoff.slack import SlackError, fetch_messages

START, END = utc(2026, 3, 2, 9), utc(2026, 3, 3, 9)


class FakeSlack:
    def __init__(self):
        self.calls = []

    def __call__(self, url, headers):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.calls.append((q, headers))
        if q["channel"] == ["CBAD"]:
            return {"ok": False, "error": "not_in_channel"}
        if "cursor" not in q:
            return {"ok": True, "has_more": True, "response_metadata": {"next_cursor": "c2"},
                    "messages": [{"ts": "1772480100.000100", "user": "U1", "text": "Heads up: keep an eye on queue"},
                                 {"ts": "1772480000.000000", "subtype": "channel_join", "user": "U2", "text": "joined"}]}
        return {"ok": True, "has_more": False,
                "messages": [{"ts": "1772470000.000000", "user": "U3", "text": "earlier", "thread_ts": "1772470000.000000"}]}


def test_paginates_filters_and_sorts():
    fake = FakeSlack()
    msgs = fetch_messages(["C1"], START, END, "tok", fake)
    assert [m.user for m in msgs] == ["U3", "U1"] and msgs[0].channel == "C1"
    assert len(fake.calls) == 2
    q, headers = fake.calls[0]
    assert q["oldest"] == [f"{START.timestamp():.6f}"] and headers["Authorization"] == "Bearer tok"


def test_errors():
    with pytest.raises(SlackError, match="SLACK_BOT_TOKEN"):
        fetch_messages(["C1"], START, END, "", FakeSlack())
    with pytest.raises(SlackError, match="not_in_channel"):
        fetch_messages(["CBAD"], START, END, "tok", FakeSlack())


def cli(*argv, **kw):
    out, err = io.StringIO(), io.StringIO()
    return run(list(argv), stdout=out, stderr=err, **kw), out.getvalue(), err.getvalue()


def test_cli_slack_channel():
    code, out, _ = cli("--slack-channel", "C1", "--now", "2026-03-03T09:00:00Z",
                       slack_get=FakeSlack(), env={"SLACK_BOT_TOKEN": "tok"})
    assert code == 0 and "keep an eye on queue" in out


def test_cli_slack_channel_errors():
    code, _, err = cli("--slack-channel", "CBAD", slack_get=FakeSlack(), env={"SLACK_BOT_TOKEN": "t"})
    assert code == 2 and "not_in_channel" in err
    with pytest.raises(SystemExit):
        cli("--slack-channel", "C1", "--slack", "x.json")
