import io
import urllib.parse

import pytest

from conftest import utc
from oncall_handoff.cli import run
from oncall_handoff.jira import JiraError, build_jql, fetch_tickets

START = utc(2026, 3, 2, 9)


def issue(key, status="Open"):
    return {"key": key, "fields": {"summary": f"task {key}", "status": {"name": status},
                                    "priority": {"name": "P1"}, "assignee": None,
                                    "created": "2026-03-02T10:00:00.000+0000",
                                    "updated": "2026-03-02T12:00:00.000+0000"}}


class FakeJira:
    def __init__(self):
        self.calls = []

    def __call__(self, url, headers):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.calls.append((url, q, headers))
        if "nextPageToken" not in q:
            return {"issues": [issue("OPS-1"), issue("OPS-2", "Done")], "nextPageToken": "t2", "isLast": False}
        return {"issues": [issue("OPS-3")], "isLast": True}


def test_jql_and_project():
    assert build_jql(START) == 'updated >= "2026-03-02 09:00" ORDER BY updated DESC'
    assert build_jql(START, "OPS").startswith('project = "OPS" AND updated')


def test_paginates_and_maps_fields():
    fake = FakeJira()
    tickets = fetch_tickets(START, "https://x.atlassian.net/", "a@b.c", "tok", "OPS", fake)
    assert [t.key for t in tickets] == ["OPS-1", "OPS-2", "OPS-3"]
    assert tickets[1].status == "Done" and tickets[0].priority == "P1"
    assert tickets[0].url == "https://x.atlassian.net/browse/OPS-1"
    assert len(fake.calls) == 2 and fake.calls[0][2]["Authorization"].startswith("Basic ")
    assert fake.calls[0][0].startswith("https://x.atlassian.net/rest/api/3/search/jql?")


def test_errors():
    with pytest.raises(JiraError, match="JIRA_URL"):
        fetch_tickets(START, "", "", "", None, FakeJira())
    with pytest.raises(JiraError, match="issues"):
        fetch_tickets(START, "https://x", "a", "t", None, lambda u, h: {})


def cli(*argv, **kw):
    out, err = io.StringIO(), io.StringIO()
    return run(list(argv), stdout=out, stderr=err, **kw), out.getvalue(), err.getvalue()


ENV = {"JIRA_URL": "https://x.atlassian.net", "JIRA_EMAIL": "a@b.c", "JIRA_TOKEN": "tok"}


def test_cli_jira():
    code, out, _ = cli("--jira", "--now", "2026-03-03T09:00:00Z", jira_get=FakeJira(), env=ENV)
    assert code == 0 and "OPS-1" in out and "OPS-2" in out


def test_cli_jira_errors():
    code, _, err = cli("--jira", jira_get=FakeJira(), env={})
    assert code == 2 and "JIRA_URL" in err
    with pytest.raises(SystemExit):
        cli("--jira", "--tickets", "x.json")
    with pytest.raises(SystemExit):
        cli("--jira-project", "OPS", "--input", "examples/shift")
