"""Post a note to Slack with ``chat.postMessage``.

The HTTP call goes through an injectable ``transport`` so tests never touch
the network. Nothing in this module runs unless the CLI is given ``--send``.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Callable

API_URL = "https://slack.com/api/chat.postMessage"
MAX_TEXT = 39000  # Slack rejects messages over 40,000 characters

Transport = Callable[[str, dict, bytes], dict]


class SlackError(RuntimeError):
    pass


def http_transport(url: str, headers: dict, body: bytes) -> dict:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


def build_payload(channel: str, text: str) -> dict:
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT].rstrip() + "\n… (truncated)"
    return {"channel": channel, "text": text, "unfurl_links": False}


def post_message(channel: str, text: str, token: str, transport: Transport = http_transport) -> dict:
    if not token:
        raise SlackError("no Slack token: set SLACK_BOT_TOKEN to a bot token with the chat:write scope")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"}
    try:
        reply = transport(API_URL, headers, json.dumps(build_payload(channel, text)).encode("utf-8"))
    except OSError as exc:
        raise SlackError(f"could not reach Slack: {exc}") from exc
    if not reply.get("ok"):
        raise SlackError(f"Slack rejected the message: {reply.get('error', 'unknown error')}")
    return reply


HISTORY_URL = "https://slack.com/api/conversations.history"
HISTORY_PAGE = 200
MAX_REQUESTS = 25  # safety stop per channel

GetTransport = Callable[[str, dict], dict]


def http_get_transport(url: str, headers: dict) -> dict:
    request = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_messages(channels: list[str], start: datetime, end: datetime, token: str,
                   transport: GetTransport = http_get_transport) -> list:
    """Read top-level messages in the window from channels given by id (read-only).

    Needs a token with the channels:history (and groups:history for private
    channels) scope. Thread replies are not fetched; each message keeps its
    thread_ts so threads that started in the window are still recognised.
    """
    from .sources import Message, parse_time

    if not token:
        raise SlackError("no Slack token: set SLACK_BOT_TOKEN to a bot token with the channels:history scope")
    headers = {"Authorization": f"Bearer {token}"}
    messages = []
    for channel in channels:
        cursor = ""
        for _ in range(MAX_REQUESTS):
            query = {"channel": channel, "oldest": f"{start.timestamp():.6f}", "latest": f"{end.timestamp():.6f}",
                     "limit": HISTORY_PAGE, "inclusive": "true"}
            if cursor:
                query["cursor"] = cursor
            try:
                reply = transport(f"{HISTORY_URL}?{urllib.parse.urlencode(query)}", headers)
            except OSError as exc:
                raise SlackError(f"could not reach Slack: {exc}") from exc
            if not reply.get("ok"):
                raise SlackError(f"Slack could not read {channel}: {reply.get('error', 'unknown error')}")
            for r in reply.get("messages") or []:
                ts = parse_time(r.get("ts"))
                if ts is None or r.get("subtype") in ("channel_join", "channel_leave"):
                    continue
                messages.append(Message(
                    ts=ts, user=str(r.get("user") or r.get("username") or "unknown"),
                    text=str(r.get("text") or "").strip(), channel=channel,
                    thread=str(r.get("thread_ts") or r.get("ts")), url=""))
            cursor = (reply.get("response_metadata") or {}).get("next_cursor") or ""
            if not reply.get("has_more") or not cursor:
                break
        else:
            raise SlackError(f"stopped after {MAX_REQUESTS} requests for {channel}; shorten --since")
    return sorted(messages, key=lambda m: m.ts)
