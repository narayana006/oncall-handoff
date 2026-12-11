"""Per-team settings read from a JSON file (``--config``)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

from .sources import CLOSED_STATUSES, InputError

KEYS = {"watch_phrases", "use_default_watch_phrases", "closed_statuses", "use_default_closed_statuses", "time_zone"}


@dataclass
class TeamConfig:
    """What a team can change about how the note is built.

    ``watch_phrases`` are plain text (not regular expressions) matched anywhere
    in a chat message, ignoring case. ``closed_statuses`` are ticket statuses that
    count as closed. Both are added to the built-in lists unless the matching
    ``use_default_*`` flag is false. ``time_zone`` is an IANA name used for the
    times shown in the note.
    """

    watch_phrases: list[str] = field(default_factory=list)
    use_default_watch_phrases: bool = True
    closed_statuses: list[str] = field(default_factory=list)
    use_default_closed_statuses: bool = True
    time_zone: str = "UTC"

    @property
    def tz(self) -> tzinfo:
        return timezone.utc if self.time_zone.upper() == "UTC" else ZoneInfo(self.time_zone)

    def watch_regex(self, default_patterns: list[str]) -> re.Pattern[str] | None:
        patterns = list(default_patterns) if self.use_default_watch_phrases else []
        patterns += [re.escape(p) for p in self.watch_phrases]
        return re.compile("|".join(patterns), re.I) if patterns else None

    def closed_set(self) -> set[str]:
        base = set(CLOSED_STATUSES) if self.use_default_closed_statuses else set()
        return base | {s.lower() for s in self.closed_statuses}


def _strings(data: dict, key: str, label: str) -> list[str]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise InputError(f"{label}: {key} must be a list of strings")
    cleaned = [v.strip() for v in value]
    if not all(cleaned):
        raise InputError(f"{label}: {key} must not contain empty strings")
    return cleaned


def _flag(data: dict, key: str, label: str) -> bool:
    value = data.get(key, True)
    if not isinstance(value, bool):
        raise InputError(f"{label}: {key} must be true or false")
    return value


def config_from_dict(data: object, label: str = "config") -> TeamConfig:
    if not isinstance(data, dict):
        raise InputError(f"{label}: expected a JSON object")
    unknown = sorted(set(data) - KEYS)
    if unknown:
        raise InputError(f"{label}: unknown setting {', '.join(unknown)} (known: {', '.join(sorted(KEYS))})")
    zone = data.get("time_zone", "UTC")
    if not isinstance(zone, str) or not zone.strip():
        raise InputError(f"{label}: time_zone must be an IANA name such as Europe/Berlin")
    config = TeamConfig(
        watch_phrases=_strings(data, "watch_phrases", label),
        use_default_watch_phrases=_flag(data, "use_default_watch_phrases", label),
        closed_statuses=_strings(data, "closed_statuses", label),
        use_default_closed_statuses=_flag(data, "use_default_closed_statuses", label),
        time_zone=zone.strip(),
    )
    try:
        _ = config.tz  # resolves the zone name
    except (KeyError, ValueError, OSError):  # ZoneInfoNotFoundError is a KeyError
        raise InputError(f"{label}: unknown time zone {zone!r}; use an IANA name such as Europe/Berlin") from None
    return config


def load_config(path: str | Path) -> TeamConfig:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise InputError(f"cannot read config {path}: {exc.strerror or exc}") from None
    except json.JSONDecodeError as exc:
        raise InputError(f"{path}: not valid JSON ({exc})") from None
    return config_from_dict(data, str(path))
