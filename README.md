# oncall-handoff

Summarize an on-call shift from exported pages, chat messages and tickets into a handoff note the next engineer can read in a minute.

**Status: first working version (0.1.0).** It reads JSON exports from files, builds the note with deterministic rules (what is still open, what was flaky, what to watch), and writes Markdown or JSON. Posting to Slack works but is a preview unless you add `--send`. Pages can be fetched live from PagerDuty, chat messages from Slack and tickets from Jira (all read-only). Tickets can be fetched live from Jira Cloud (read-only). It can also stay running and write a note at each shift change (`--schedule`), and a team settings file (`--config`) adds watch phrases and closed ticket statuses and sets the time zone the note is written in.

## Install

```bash
pip install git+https://github.com/narayana006/oncall-handoff
```

Python 3.10 or newer, no third-party dependencies.

## Quick start

The repository includes a fictional shift in `examples/shift/`. `--now` pins the end of the shift so the output is reproducible; leave it out to use the current time.

```console
$ oncall-handoff --input examples/shift --since 24h --now 2026-03-03T09:00:00Z
# On-call handoff

Shift window: 2026-03-02 09:00 to 2026-03-03 09:00 UTC

**7 pages** (5 high urgency), **2 still open**, **1 flaky alert**, **2 open tickets**.

## Still open

- **orders-db**: [Replication lag above 30s on orders-db replica 2](https://pager.example.com/incidents/P1001) (high urgency, acknowledged, open 34.3 h, since Sun 22:40, carried over from before this shift)
- **edge-proxy**: [Certificate for api.example.com expires in 6 days](https://pager.example.com/incidents/P1007) (low urgency, triggered, open 3.0 h, since Tue 06:00)
- [OPS-412](https://tickets.example.com/OPS-412): Replay failed payment webhooks from 2 March 19:30-20:10 (Open, P1, assignee tomas)
- [OPS-409](https://tickets.example.com/OPS-409): Tune checkout-api latency alert threshold (In Progress, P3, unassigned)

## Flaky or noisy

- **checkout-api**: checkout-api p99 latency above 920ms (fired 3 times between Mon 10:12 and Tue 02:31; median time to clear 7 min; mostly self-clearing: likely flapping, consider tuning the threshold)

## Watch

- **email-worker**: [Queue depth above 10000 on email-worker](https://pager.example.com/incidents/P1008) was resolved at Tue 08:05, shortly before handoff. It may recur.
- priya in #incidents, Mon 20:15: Enabled the retry queue as a workaround. Failed webhooks from 19:30 to 20:10 still need to be replayed.
- priya in #incidents, Mon 21:15: Resolving. Follow-up: replay job is tracked in OPS-412.
- priya in #oncall, Tue 02:40: Heads up for next shift: orders-db replica 2 is still lagging, the DBA team is rebuilding it. Do not fail over to it.
- priya in #incidents, Tue 08:50: Queue drained. Workers are still at 8, someone needs to scale them back down tomorrow.

## Resolved this shift

- Mon 10:12 **checkout-api**: [checkout-api p99 latency above 800ms](https://pager.example.com/incidents/P1002) (resolved in 7 min)
- Mon 11:05 **search-indexer**: [Disk usage 91% on search-indexer-3](https://pager.example.com/incidents/P1003) (resolved in 1.5 h)
- Mon 14:48 **checkout-api**: [checkout-api p99 latency above 850ms](https://pager.example.com/incidents/P1004) (resolved in 5 min)
- Mon 19:30 **payments-gateway**: [Payment webhook failures above 5%](https://pager.example.com/incidents/P1005) (resolved in 1.7 h)
- Tue 02:31 **checkout-api**: [checkout-api p99 latency above 920ms](https://pager.example.com/incidents/P1006) (resolved in 8 min)
- Tue 07:20 **email-worker**: [Queue depth above 10000 on email-worker](https://pager.example.com/incidents/P1008) (resolved in 45 min)

## Tickets closed

- [OPS-405](https://tickets.example.com/OPS-405): Expand search-indexer-3 data volume (Done, P2, assignee lena)

## Busiest threads

- #incidents, Mon 19:35, 4 replies from 3 people: payments-gateway: webhook failures at 7%, looking now

## Numbers

- Pages by service: checkout-api 3, edge-proxy 1, email-worker 1, payments-gateway 1, search-indexer 1
- Median time to resolve: 26 min
```

## What goes into the note

| Section | Rule |
| --- | --- |
| Still open | Pages that are not resolved, including ones that fired before the window ("carried over"), high urgency first. Tickets created or updated in the window whose status is not a closed one. Urgent tickets (P0/P1, critical, high, ...) first. |
| Flaky or noisy | Pages for the same service whose titles match after numbers and ids are removed, so "latency above 800ms" and "latency above 920ms" are one alert. An alert that fired at least `--flaky-threshold` times (default 2) is listed; if most firings cleared within 10 minutes it is called out as flapping. |
| Watch | High-urgency pages resolved in the last 2 hours of the shift, and chat messages containing handoff phrases such as "heads up", "keep an eye", "workaround", "follow-up", "still failing", "silenced", "tomorrow", "next shift". |
| Resolved this shift | Every resolved page with its time to resolve. |
| Tickets closed | Tickets updated in the window that are now in a closed status. |
| Busiest threads | Up to three chat threads with at least two replies, by reply count. |
| Numbers | Pages per service and the median time to resolve. |

Times are shown in UTC unless a [team settings file](#team-settings) names another time zone.

## Input files

Pass a directory with `--input DIR` (it looks for `pages.json`, `slack.json` and `tickets.json`; each is optional) or name files individually with `--pages`, `--slack` and `--tickets`. Each file is a JSON list of objects, or an object wrapping the list.

| File | Wrapper keys | Fields read |
| --- | --- | --- |
| pages | `incidents`, `pages` | `id`/`incident_number`, `title`/`summary`, `service` (string or `{"summary": ...}`), `urgency`, `status` (`triggered`, `acknowledged`, `resolved`), `created_at` (required), `resolved_at`, `html_url` |
| slack | `messages` | `ts` (required), `user_name`/`user`, `text`, `channel`, `thread_ts`, `permalink` |
| tickets | `issues`, `tickets` | `key`/`id`, `title`/`summary`, `status`, `priority`, `assignee`, `created_at`/`created`, `updated_at`/`updated`, `url`; a nested `fields` object is flattened |

Timestamps may be ISO 8601 or epoch seconds (as Slack exports them). The page fields follow the shape of a PagerDuty incidents export and the ticket fields a Jira issue search, so those can usually be passed through unchanged.

## Fetching pages from PagerDuty

Instead of exporting pages, let the tool read them. Set `PAGERDUTY_TOKEN` to a read-only REST API key and add `--pagerduty`:

```bash
export PAGERDUTY_TOKEN=...   # read-only API key
oncall-handoff --pagerduty --slack slack.json --tickets tickets.json --since 12h
```

It only issues `GET /incidents`: once for incidents created in the window, and once for incidents that are still triggered or acknowledged, so alerts that fired before the shift show up as "carried over". `--pagerduty` replaces `--pages`/`pages.json`; the two cannot be combined. This has been tested with a fake transport only, not against a live PagerDuty account.

## Fetching tickets from Jira

Set `JIRA_URL` (for example `https://yourteam.atlassian.net`), `JIRA_EMAIL` and `JIRA_TOKEN` (an Atlassian API token) and add `--jira`; add `--jira-project KEY` to limit it to one project:

```bash
export JIRA_URL=https://yourteam.atlassian.net JIRA_EMAIL=you@example.com JIRA_TOKEN=...
oncall-handoff --pagerduty --jira --jira-project OPS --since 12h
```

It only issues `GET /rest/api/3/search/jql` (Jira Cloud) for issues updated since the start of the window, following pagination (up to 20 requests of 100). `--jira` replaces `--tickets`/`tickets.json`; the two cannot be combined. Tested with a fake transport only, not against a live Jira site; Jira Server / Data Center is not supported.

## Fetching chat from Slack

Instead of a chat export, read channels directly. Set `SLACK_BOT_TOKEN` to a bot token with `channels:history` (and `groups:history` for private channels) and pass channel **ids** (not names), repeating the flag for several channels:

```bash
export SLACK_BOT_TOKEN=xoxb-...
oncall-handoff --input examples/shift --slack-channel C0INCIDENTS --slack-channel C0ONCALL --since 12h
```

It only calls `conversations.history`. Top-level messages in the window are read; thread replies are not fetched (so "busiest threads" has less to show than with a full export), and users appear as Slack ids. `--slack-channel` replaces `--slack`/`slack.json`. Tested with a fake transport only, not against a live workspace.

## Options

```text
--config FILE          team settings as JSON: watch phrases, closed statuses, time zone
--jira                 fetch tickets from Jira Cloud (needs JIRA_URL, JIRA_EMAIL, JIRA_TOKEN)
--jira-project KEY     with --jira, only this project
--slack-channel ID     fetch messages from a Slack channel id (repeatable; needs SLACK_BOT_TOKEN)
--pagerduty            fetch pages from the PagerDuty API (needs PAGERDUTY_TOKEN)
--since 12h|24h|7d     length of the shift window (default 24h)
--now TIME             end of the window, ISO 8601 (default: current time)
--schedule HH:MM[,..]  keep running; write a note at each shift change (UTC)
--max-runs N           with --schedule, stop after N notes
--format markdown|json output format (default markdown)
-o, --output FILE      write to a file instead of stdout
--title TEXT           note heading (default "On-call handoff")
--flaky-threshold N    firings needed to call an alert flaky (default 2)
--post CHANNEL         render for Slack; preview only unless --send
--send                 with --post, really post (reads SLACK_BOT_TOKEN)
```

Exit codes: `0` success, `1` Slack post failed, `2` bad input, PagerDuty error or usage.

## Team settings

Put what differs between teams in a JSON file and pass it with `--config`. Every key is optional. The repository includes [examples/team.json](examples/team.json):

```json
{
  "time_zone": "America/New_York",
  "watch_phrases": ["do not fail over", "rebuilding"],
  "closed_statuses": ["Shipped", "Won't Do"]
}
```

```console
$ oncall-handoff --input examples/shift --now 2026-03-03T09:00:00Z --config examples/team.json
# On-call handoff

Shift window: 2026-03-02 04:00 to 2026-03-03 04:00 America/New_York

**7 pages** (5 high urgency), **2 still open**, **1 flaky alert**, **2 open tickets**.

## Still open

- **orders-db**: [Replication lag above 30s on orders-db replica 2](https://pager.example.com/incidents/P1001) (high urgency, acknowledged, open 34.3 h, since Sun 17:40, carried over from before this shift)
...
```

| Key | Meaning |
| --- | --- |
| `time_zone` | IANA name (`Europe/Berlin`, `Asia/Kolkata`, ...). Every time in the Markdown and Slack note is shown in this zone, daylight saving included. Default `UTC`. |
| `watch_phrases` | Extra phrases that put a chat message in the "Watch" section. Plain text, not regular expressions; matched anywhere in the message, ignoring case. |
| `use_default_watch_phrases` | `false` drops the built-in phrase list so only `watch_phrases` apply. Default `true`. |
| `closed_statuses` | Extra ticket statuses that count as closed (ignoring case), for workflows with statuses like "Shipped". |
| `use_default_closed_statuses` | `false` drops the built-in list (done, closed, resolved, cancelled, won't fix, duplicate). Default `true`. |

An unknown key, a wrong type or an unknown time zone is an error (exit code 2), so a typo does not silently fall back to the defaults.

What the time zone does not change: `--now` and `--schedule` are still read as UTC, the window is still "the last `--since`" rather than a local calendar day, and `--format json` keeps UTC timestamps. Time zone names come from the system's zone database; on Windows install the `tzdata` package from PyPI.

## Posting to Slack

`--post` on its own is a dry run: it prints the Slack-formatted message and sends nothing.

```console
$ oncall-handoff --input examples/shift --now 2026-03-03T09:00:00Z --post '#oncall'
Dry run: would post the following to #oncall. Add --send to post it.

*On-call handoff*

Shift window: 2026-03-02 09:00 to 2026-03-03 09:00 UTC

*7 pages* (5 high urgency), *2 still open*, *1 flaky alert*, *2 open tickets*.

*Still open*
...
```

To send it, add `--send` and set `SLACK_BOT_TOKEN` to a bot token with the `chat:write` scope. The message goes through Slack's `chat.postMessage` API. This path is covered by tests using a fake transport; it has not been exercised against a real Slack workspace yet.

## Running at shift change

`--schedule` keeps the process running and produces a note at each shift change. Give it one or more UTC times; at each one the tool builds the note for the window ending at that moment (`--since` long) and then waits for the next.

```bash
oncall-handoff --pagerduty --jira --slack-channel C0INCIDENTS \
  --since 12h --schedule 09:00,21:00 -o 'handoff-%Y%m%d-%H%M.md'
```

- The `-o` path accepts `strftime` codes, filled in from the shift-change time, so each run writes its own file. Without `-o` the note goes to stdout; with `--post CHANNEL --send` it is posted each time.
- A run that fails (an API error, for example) is logged to stderr and the schedule carries on; the exit code is the worst one seen. `--max-runs N` stops after N notes, which is handy for testing.
- Schedule times are UTC, even when `--config` sets a `time_zone` (that only changes the times shown in the note). The process has to stay alive (run it under systemd, a container or a terminal multiplexer); it does not install itself as a service.
- `--schedule` cannot be combined with `--now`.

If you would rather let the operating system schedule it, a one-shot cron entry also works:

```cron
0 9 * * * oncall-handoff --input /var/lib/oncall/export --since 24h -o /var/lib/oncall/handoff.md
```

## Features

- [x] Read pages, chat threads and tickets for a time window (from JSON export files)
- [x] Summarize open issues, flaky systems and things to watch
- [x] Write Markdown or JSON; post to Slack behind an explicit `--send`
- [x] Pull pages directly from the PagerDuty API (`--pagerduty`)
- [x] Pull chat messages directly from the Slack API (`--slack-channel`)
- [x] Pull tickets directly from Jira Cloud (`--jira`)
- [x] Scheduled run at shift change (`--schedule`)
- [x] Per-team configuration (watch phrases, closed statuses, time zone) with `--config`

## Limitations

- Pages (PagerDuty), chat (Slack) and tickets (Jira Cloud) can come live; other ticket systems need a JSON export. Slack fetching skips thread replies.
- The PagerDuty fetch has only been tested against a fake transport, and stops after 50 requests (5,000 incidents).
- The summary is rule-based. "Watch" items come from a phrase list, so a note worded unusually is missed and an unrelated message containing "watch" is included. `--config` can add phrases or replace the list, but they are literal text, not patterns.
- Alerts are grouped by service and title text. Two different titles for the same underlying problem are not linked, and pages are not correlated with tickets or threads.
- The note can be shown in a team's time zone, but `--schedule` and `--now` are UTC only, and the flaky threshold, the 10-minute flapping cut-off and the 2-hour "recently resolved" window are not in the settings file.
- Slack user ids are shown as they appear in the export; they are not resolved to names.
- The real Slack call has only been tested with a fake transport.

## Development

```bash
git clone https://github.com/narayana006/oncall-handoff
cd oncall-handoff
pip install -e ".[test]"
pytest
```

## Contributing

Issues and pull requests are welcome, especially sample exports (with anything private removed) that the loaders do not handle, and handoff phrases the "Watch" rule misses.

## Author

Built and maintained by [Narayana Vemburaj](https://github.com/narayana006).

## License

[MIT](LICENSE)
