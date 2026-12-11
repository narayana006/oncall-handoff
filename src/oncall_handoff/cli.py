"""Command-line interface for oncall-handoff."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .analyze import analyze
from .config import TeamConfig, load_config
from .jira import fetch_tickets, http_transport as jira_transport
from .pagerduty import fetch_pages, http_transport as pd_transport
from .render import to_dict, to_markdown, to_slack
from .schedule import parse_schedule, run_schedule
from .slack import SlackError, fetch_messages, http_get_transport, http_transport, post_message
from .sources import InputError, Shift, load_directory, load_messages, load_pages, load_tickets, parse_duration, parse_time


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="oncall-handoff",
        description="Summarize an on-call shift from exported pages, chat messages and tickets.",
    )
    p.add_argument("--version", action="version", version=f"oncall-handoff {__version__}")
    src = p.add_argument_group("input (JSON exports)")
    src.add_argument("--input", metavar="DIR", help="directory with pages.json, slack.json and/or tickets.json")
    src.add_argument("--pages", metavar="FILE", help="pager incidents export")
    src.add_argument("--slack", metavar="FILE", help="chat messages export")
    src.add_argument("--tickets", metavar="FILE", help="tickets export")
    src.add_argument("--pagerduty", action="store_true",
                     help="fetch pages from the PagerDuty API for the window (read-only; needs PAGERDUTY_TOKEN)")
    src.add_argument("--jira", action="store_true",
                     help="fetch tickets updated in the window from Jira Cloud (read-only; needs JIRA_URL, JIRA_EMAIL, JIRA_TOKEN)")
    src.add_argument("--jira-project", metavar="KEY", help="with --jira, only this project")
    src.add_argument("--slack-channel", metavar="ID", action="append", default=[],
                     help="fetch messages from this Slack channel id (repeatable; read-only; needs SLACK_BOT_TOKEN)")
    src.add_argument("--config", metavar="FILE",
                     help="team settings as JSON: watch_phrases, closed_statuses, time_zone")
    win = p.add_argument_group("time window")
    win.add_argument("--since", default="24h", help="how far back the shift goes, e.g. 12h, 24h, 7d (default 24h)")
    win.add_argument("--now", metavar="TIME", help="end of the shift as ISO 8601 (default: the current time)")
    sch = p.add_argument_group("scheduling")
    sch.add_argument("--schedule", metavar="HH:MM[,HH:MM]",
                     help="stay running and produce a note at each shift change (UTC times, e.g. 09:00,21:00)")
    sch.add_argument("--max-runs", type=int, metavar="N", help="with --schedule, stop after N notes (default: run forever)")
    out = p.add_argument_group("output")
    out.add_argument("--format", choices=["markdown", "json"], default="markdown")
    out.add_argument("--output", "-o", metavar="FILE", help="write the note to a file instead of stdout")
    out.add_argument("--title", default="On-call handoff")
    out.add_argument("--flaky-threshold", type=int, default=2, metavar="N",
                     help="an alert that fired at least N times in the window is flaky (default 2)")
    out.add_argument("--post", metavar="CHANNEL", help="Slack channel to post to; previews only unless --send")
    out.add_argument("--send", action="store_true",
                     help="with --post, really send the message (needs SLACK_BOT_TOKEN)")
    return p


def _strip_options(argv: list[str], names: set[str]) -> list[str]:
    """Drop ``--name value`` and ``--name=value`` pairs for the given option names."""
    kept, skip = [], False
    for tok in argv:
        if skip:
            skip = False
        elif tok in names:
            skip = True
        elif tok.split("=", 1)[0] in names and "=" in tok:
            continue
        else:
            kept.append(tok)
    return kept


def _expand_output(argv: list[str], boundary: datetime) -> list[str]:
    """Apply strftime codes (e.g. handoff-%Y%m%d-%H%M.md) to the -o/--output path."""
    out, expect = [], False
    for tok in argv:
        if expect:
            tok, expect = boundary.strftime(tok), False
        elif tok in ("-o", "--output"):
            expect = True
        elif tok.startswith("--output="):
            tok = "--output=" + boundary.strftime(tok.split("=", 1)[1])
        out.append(tok)
    return out


def run(argv: list[str] | None = None, *, transport=http_transport, pd_transport=pd_transport, jira_get=jira_transport, slack_get=http_get_transport, env=os.environ,
        stdout=None, stderr=None, clock=None, sleep=None) -> int:
    stdout, stderr = stdout or sys.stdout, stderr or sys.stderr
    clock = clock or (lambda: datetime.now(timezone.utc))
    sleep = sleep or time.sleep
    parser = build_parser()
    args = parser.parse_args(argv)
    if not (args.input or args.pages or args.slack or args.tickets or args.pagerduty or args.slack_channel or args.jira):
        parser.error("no input: pass --input DIR, --pagerduty, or at least one of --pages, --slack, --tickets")
    if args.pagerduty and args.pages:
        parser.error("use either --pagerduty or --pages, not both")
    if args.slack and args.slack_channel:
        parser.error("use either --slack-channel or --slack, not both")
    if args.jira and args.tickets:
        parser.error("use either --jira or --tickets, not both")
    if args.jira_project and not args.jira:
        parser.error("--jira-project needs --jira")
    if args.send and not args.post:
        parser.error("--send needs --post CHANNEL")
    if args.max_runs is not None and not args.schedule:
        parser.error("--max-runs needs --schedule")
    if args.schedule:
        if args.now:
            parser.error("--schedule picks the end of each window itself; do not combine it with --now")
        if args.max_runs is not None and args.max_runs < 1:
            parser.error("--max-runs must be at least 1")
        try:
            times = parse_schedule(args.schedule)
        except InputError as exc:
            parser.error(str(exc))
        base = _strip_options(list(argv if argv is not None else sys.argv[1:]), {"--schedule", "--max-runs"})
        kwargs = dict(transport=transport, pd_transport=pd_transport, jira_get=jira_get, slack_get=slack_get,
                      env=env, stdout=stdout, stderr=stderr)

        def job(boundary: datetime) -> int:
            child = _expand_output(base, boundary) + ["--now", boundary.strftime("%Y-%m-%dT%H:%M:%SZ")]
            return run(child, **kwargs)

        return run_schedule(times, job, max_runs=args.max_runs, clock=clock, sleep=sleep,
                            log=lambda m: print(f"oncall-handoff: {m}", file=stderr))
    try:
        config = load_config(args.config) if args.config else TeamConfig()
        end = parse_time(args.now) if args.now else datetime.now(timezone.utc)
        start = end - parse_duration(args.since)
        shift = load_directory(args.input) if args.input else Shift()
        if args.pages:
            shift.pages = load_pages(args.pages)
        if args.pagerduty:
            shift.pages = fetch_pages(start, end, env.get("PAGERDUTY_TOKEN", ""), pd_transport)
        if args.slack:
            shift.messages = load_messages(args.slack)
        if args.slack_channel:
            try:
                shift.messages = fetch_messages(args.slack_channel, start, end, env.get("SLACK_BOT_TOKEN", ""), slack_get)
            except SlackError as exc:
                raise InputError(str(exc)) from None
        if args.tickets:
            shift.tickets = load_tickets(args.tickets)
        if args.jira:
            shift.tickets = fetch_tickets(start, env.get("JIRA_URL", ""), env.get("JIRA_EMAIL", ""),
                                          env.get("JIRA_TOKEN", ""), args.jira_project, jira_get)
    except InputError as exc:
        print(f"oncall-handoff: {exc}", file=stderr)
        return 2

    report = analyze(shift, start, end, flaky_threshold=args.flaky_threshold, config=config)
    markdown = to_markdown(report, title=args.title, tz=config.tz)
    text = json.dumps(to_dict(report), indent=2) + "\n" if args.format == "json" else markdown

    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"Wrote {args.output}", file=stderr)
    elif not args.post:
        stdout.write(text)

    if args.post:
        slack_text = to_slack(markdown)
        if not args.send:
            print(f"Dry run: would post the following to {args.post}. Add --send to post it.\n", file=stderr)
            stdout.write(slack_text)
            return 0
        try:
            post_message(args.post, slack_text, env.get("SLACK_BOT_TOKEN", ""), transport)
        except SlackError as exc:
            print(f"oncall-handoff: {exc}", file=stderr)
            return 1
        print(f"Posted handoff note to {args.post}", file=stderr)
    return 0


def main() -> int:
    return run()


if __name__ == "__main__":
    sys.exit(main())
