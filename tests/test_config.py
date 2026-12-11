import io
import json

import pytest

from conftest import NOW, utc
from oncall_handoff.analyze import analyze
from oncall_handoff.cli import run
from oncall_handoff.config import TeamConfig, config_from_dict, load_config
from oncall_handoff.render import to_markdown
from oncall_handoff.sources import InputError, Message, Page, Shift, Ticket

START, END = utc(2026, 3, 2, 9), utc(2026, 3, 3, 9)


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    code = run(list(argv), stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def write(tmp_path, data):
    path = tmp_path / "team.json"
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def messages(*texts):
    return [Message(ts=utc(2026, 3, 2, 12, i), user="sam", text=t) for i, t in enumerate(texts)]


def test_defaults_match_no_config():
    config = config_from_dict({})
    assert config == TeamConfig() and config.time_zone == "UTC"
    assert "done" in config.closed_set()


def test_extra_watch_phrases_are_literal_and_case_insensitive():
    shift = Shift(messages=messages("Rolled BACK the deploy (v2.1)", "heads up, disk is filling", "all fine", "v2x1"))
    plain = analyze(shift, START, END)
    assert [m.text for m in plain.watch_messages] == ["heads up, disk is filling"]
    config = TeamConfig(watch_phrases=["rolled back", "v2.1"])
    report = analyze(shift, START, END, config=config)
    assert [m.text for m in report.watch_messages] == ["Rolled BACK the deploy (v2.1)", "heads up, disk is filling"]


def test_default_watch_phrases_can_be_replaced_or_switched_off():
    shift = Shift(messages=messages("heads up, disk is filling", "paged the DBA"))
    only = TeamConfig(watch_phrases=["paged the dba"], use_default_watch_phrases=False)
    assert [m.text for m in analyze(shift, START, END, config=only).watch_messages] == ["paged the DBA"]
    none = TeamConfig(use_default_watch_phrases=False)
    assert analyze(shift, START, END, config=none).watch_messages == []


def test_closed_statuses_extend_or_replace_defaults():
    tickets = [Ticket(key="A-1", title="a", status="Shipped", updated=utc(2026, 3, 2, 10)),
               Ticket(key="A-2", title="b", status="Done", updated=utc(2026, 3, 2, 10))]
    plain = analyze(Shift(tickets=tickets), START, END)
    assert [t.key for t in plain.open_tickets] == ["A-1"]
    extended = analyze(Shift(tickets=tickets), START, END, config=TeamConfig(closed_statuses=["shipped"]))
    assert extended.open_tickets == [] and [t.key for t in extended.closed_tickets] == ["A-1", "A-2"]
    replaced = analyze(Shift(tickets=tickets), START, END,
                       config=TeamConfig(closed_statuses=["Shipped"], use_default_closed_statuses=False))
    assert [t.key for t in replaced.open_tickets] == ["A-2"]


def test_time_zone_changes_displayed_times_only():
    page = Page(id="P1", title="Disk full", service="db", urgency="high", status="resolved",
                created=utc(2026, 3, 2, 23, 30), resolved=utc(2026, 3, 3, 0, 0))
    report = analyze(Shift(pages=[page]), START, END)
    utc_note = to_markdown(report)
    assert "Shift window: 2026-03-02 09:00 to 2026-03-03 09:00 UTC" in utc_note
    assert "- Mon 23:30 **db**" in utc_note
    berlin = to_markdown(report, tz=TeamConfig(time_zone="Europe/Berlin").tz)
    assert "Shift window: 2026-03-02 10:00 to 2026-03-03 10:00 Europe/Berlin" in berlin
    assert "- Tue 00:30 **db**" in berlin and "(resolved in 30 min)" in berlin


def test_time_zone_follows_daylight_saving():
    report = analyze(Shift(), utc(2026, 7, 1, 9), utc(2026, 7, 2, 9))
    note = to_markdown(report, tz=TeamConfig(time_zone="Europe/Berlin").tz)
    assert "2026-07-01 11:00 to 2026-07-02 11:00 Europe/Berlin" in note


@pytest.mark.parametrize("data, message", [
    ([], "expected a JSON object"),
    ({"timezone": "UTC"}, "unknown setting timezone"),
    ({"time_zone": "Mars/Olympus"}, "unknown time zone 'Mars/Olympus'"),
    ({"time_zone": 5}, "time_zone must be an IANA name"),
    ({"watch_phrases": "rollback"}, "watch_phrases must be a list of strings"),
    ({"watch_phrases": ["ok", " "]}, "watch_phrases must not contain empty strings"),
    ({"closed_statuses": [1]}, "closed_statuses must be a list of strings"),
    ({"use_default_watch_phrases": "no"}, "use_default_watch_phrases must be true or false"),
])
def test_bad_config_is_rejected(data, message):
    with pytest.raises(InputError, match=message):
        config_from_dict(data)


def test_load_config_errors(tmp_path):
    with pytest.raises(InputError, match="cannot read config"):
        load_config(tmp_path / "missing.json")
    with pytest.raises(InputError, match="not valid JSON"):
        load_config(write(tmp_path, "{nope"))


def test_cli_applies_config(examples, tmp_path):
    path = write(tmp_path, {"time_zone": "America/New_York", "watch_phrases": ["rebuilding"],
                            "closed_statuses": ["In Progress"]})
    code, out, _ = cli("--input", str(examples), "--now", NOW, "--config", str(path))
    assert code == 0
    assert "Shift window: 2026-03-02 04:00 to 2026-03-03 04:00 America/New_York" in out
    assert "**1 open ticket**" in out
    closed = out.split("## Tickets closed")[1].split("##")[0]
    assert "OPS-409" in closed and "OPS-405" in closed


def test_cli_example_config(examples):
    code, out, _ = cli("--input", str(examples), "--now", NOW, "--config", str(examples.parent / "team.json"))
    assert code == 0 and "America/New_York" in out


def test_cli_bad_config_exits_2(examples, tmp_path):
    code, out, err = cli("--input", str(examples), "--now", NOW, "--config", str(write(tmp_path, {"zone": "UTC"})))
    assert code == 2 and out == "" and "unknown setting zone" in err
