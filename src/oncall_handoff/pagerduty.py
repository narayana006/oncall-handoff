"""Fetch incidents straight from the PagerDuty REST API (read-only).

Only ``GET /incidents`` is used. The HTTP call goes through an injectable
``transport`` so tests never touch the network.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Callable

from .sources import InputError, Page, pages_from_records

API_URL = "https://api.pagerduty.com/incidents"
PAGE_SIZE = 100
MAX_REQUESTS = 50  # safety stop: 5,000 incidents is far more than one shift

Transport = Callable[[str, dict], dict]


class PagerDutyError(InputError):
    """The PagerDuty API could not be read; the message says why."""


def http_transport(url: str, headers: dict) -> dict:
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise PagerDutyError(f"PagerDuty rejected the token (HTTP {exc.code}); check PAGERDUTY_TOKEN") from None
        raise PagerDutyError(f"PagerDuty returned HTTP {exc.code}") from None
    except (urllib.error.URLError, OSError) as exc:
        raise PagerDutyError(f"could not reach PagerDuty: {getattr(exc, 'reason', exc)}") from None


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_url(start: datetime | None, end: datetime | None, statuses: tuple[str, ...], offset: int = 0) -> str:
    query: list[tuple[str, object]] = []
    if start and end:
        query += [("since", _iso(start)), ("until", _iso(end))]
    query += [("limit", PAGE_SIZE), ("offset", offset), ("sort_by", "created_at"), ("time_zone", "UTC")]
    query += [("statuses[]", st) for st in statuses]
    return f"{API_URL}?{urllib.parse.urlencode(query)}"


def _collect(headers: dict, transport: Transport, start, end, statuses) -> list[dict]:
    records: list[dict] = []
    offset = 0
    for _ in range(MAX_REQUESTS):
        reply = transport(build_url(start, end, statuses, offset), headers)
        batch = reply.get("incidents")
        if not isinstance(batch, list):
            raise PagerDutyError("unexpected PagerDuty response: no 'incidents' list")
        records.extend(r for r in batch if isinstance(r, dict))
        if not reply.get("more") or not batch:
            return records
        offset += len(batch)
    raise PagerDutyError(f"stopped after {MAX_REQUESTS} requests; shorten --since")


def fetch_pages(start: datetime, end: datetime, token: str, transport: Transport = http_transport) -> list[Page]:
    """Incidents created in the window, plus incidents still open that fired earlier (carried over)."""
    if not token:
        raise PagerDutyError("no PagerDuty token: set PAGERDUTY_TOKEN to a read-only REST API key")
    headers = {
        "Authorization": f"Token token={token}",
        "Accept": "application/vnd.pagerduty+json;version=2",
    }
    in_window = _collect(headers, transport, start, end, ("triggered", "acknowledged", "resolved"))
    still_open = _collect(headers, transport, None, None, ("triggered", "acknowledged"))
    seen = {r.get("id") for r in in_window}
    carried = [r for r in still_open if r.get("id") not in seen]
    return pages_from_records(in_window + carried, "PagerDuty")
