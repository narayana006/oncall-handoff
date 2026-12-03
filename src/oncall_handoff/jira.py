"""Fetch tickets straight from the Jira Cloud REST API (read-only).

Only ``GET /rest/api/3/search/jql`` is used. The HTTP call goes through an
injectable ``transport`` so tests never touch the network.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Callable

from .sources import InputError, Ticket, tickets_from_records

PAGE_SIZE = 100
MAX_REQUESTS = 20
FIELDS = "summary,status,priority,assignee,created,updated"

Transport = Callable[[str, dict], dict]


class JiraError(InputError):
    """The Jira API could not be read; the message says why."""


def http_transport(url: str, headers: dict) -> dict:
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise JiraError(f"Jira rejected the credentials (HTTP {exc.code}); check JIRA_EMAIL and JIRA_TOKEN") from None
        raise JiraError(f"Jira returned HTTP {exc.code}") from None
    except (urllib.error.URLError, OSError) as exc:
        raise JiraError(f"could not reach Jira: {getattr(exc, 'reason', exc)}") from None


def build_jql(start: datetime, project: str | None = None) -> str:
    since = start.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M")
    jql = f'updated >= "{since}"'
    if project:
        jql = f'project = "{project.replace(chr(34), "")}" AND {jql}'
    return jql + " ORDER BY updated DESC"


def build_url(base: str, jql: str, page_token: str | None = None) -> str:
    query = [("jql", jql), ("fields", FIELDS), ("maxResults", PAGE_SIZE)]
    if page_token:
        query.append(("nextPageToken", page_token))
    return f"{base.rstrip('/')}/rest/api/3/search/jql?{urllib.parse.urlencode(query)}"


def fetch_tickets(start: datetime, base_url: str, email: str, token: str, project: str | None = None,
                  transport: Transport = http_transport) -> list[Ticket]:
    """Issues updated since ``start`` (newest first), optionally limited to one project."""
    if not (base_url and email and token):
        raise JiraError("missing Jira settings: set JIRA_URL, JIRA_EMAIL and JIRA_TOKEN")
    auth = base64.b64encode(f"{email}:{token}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}", "Accept": "application/json"}
    jql = build_jql(start, project)
    records: list[dict] = []
    page_token = None
    for _ in range(MAX_REQUESTS):
        reply = transport(build_url(base_url, jql, page_token), headers)
        batch = reply.get("issues")
        if not isinstance(batch, list):
            raise JiraError("unexpected Jira response: no 'issues' list")
        for issue in batch:
            if isinstance(issue, dict):
                issue = dict(issue)
                issue.setdefault("url", f"{base_url.rstrip('/')}/browse/{issue.get('key', '')}")
                records.append(issue)
        page_token = reply.get("nextPageToken")
        if reply.get("isLast", not page_token) or not page_token:
            return tickets_from_records(records)
    raise JiraError(f"stopped after {MAX_REQUESTS} requests; shorten --since")
