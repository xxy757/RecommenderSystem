"""A-share trading session calendar (pure date helpers).

The built-in holiday set mirrors ``server-go/internal/calendar/calendar.go``
and can be extended with the same ``HUB_HOLIDAY_FILE`` JSON array override used
by the Go service.  Coverage is intentionally bounded to the years for which
this module carries an exchange holiday calendar; outside that range callers
receive ``None`` instead of a guessed weekday.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Set, Tuple

# The built-in holiday list below is kept in sync with
# server-go/internal/calendar/calendar.go (builtinHolidays).  Dates outside
# this explicit coverage are unknown and must never be guessed.
CALENDAR_MIN_DATE = date(2025, 1, 1)
CALENDAR_MAX_DATE = date(2027, 12, 31)

_BUILTIN_HOLIDAYS = frozenset(
    {
        # 2025
        "2025-01-01",
        "2025-01-28", "2025-01-29", "2025-01-30", "2025-01-31", "2025-02-03", "2025-02-04",
        "2025-04-04",
        "2025-05-01", "2025-05-02", "2025-05-05",
        "2025-06-02",
        "2025-10-01", "2025-10-02", "2025-10-03", "2025-10-06", "2025-10-07", "2025-10-08",
        # 2026
        "2026-01-01", "2026-01-02",
        "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-23",
        "2026-04-06",
        "2026-05-01", "2026-05-04", "2026-05-05",
        "2026-06-19",
        "2026-09-25",
        "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
        # 2027 (statutory baseline; refine with exchange notice via HUB_HOLIDAY_FILE)
        "2027-01-01",
        "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10", "2027-02-11",
        "2027-04-05",
        "2027-05-03", "2027-05-04", "2027-05-05",
        "2027-06-09",
        "2027-09-15",
        "2027-10-01", "2027-10-04", "2027-10-05", "2027-10-06", "2027-10-07",
    }
)

_override_cache: dict[Tuple[str, Optional[int], Optional[int]], frozenset[str]] = {}
SHANGHAI_TZ = timezone(timedelta(hours=8))


def _as_date(value: date) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


def _holidays() -> Set[str]:
    holidays = set(_BUILTIN_HOLIDAYS)
    override = os.environ.get("HUB_HOLIDAY_FILE")
    if not override:
        return holidays
    path = Path(override)
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        cached = _override_cache.get(key)
        if cached is None:
            extra: list[str] = []
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, str) and len(item) == 10:
                        extra.append(item)
            cached = frozenset(extra)
            _override_cache[key] = cached
            # Keep the cache bounded in long-running processes/tests.
            if len(_override_cache) > 16:
                for old_key in list(_override_cache)[:-8]:
                    _override_cache.pop(old_key, None)
        holidays.update(cached)
    except (OSError, ValueError, TypeError):
        # Match the Go calendar: an unreadable/invalid override is ignored.
        pass
    return holidays


def is_session(day: date) -> bool:
    """Return whether ``day`` is a known A-share trading session."""
    value = _as_date(day)
    if value is None:
        return False
    if value < CALENDAR_MIN_DATE or value > CALENDAR_MAX_DATE:
        return False
    if value.weekday() >= 5:
        return False
    return value.isoformat() not in _holidays()


def next_session(day: date) -> Optional[date]:
    """Return the exact next trading session after ``day`` within coverage.

    ``day`` itself may be a week-end/holiday inside coverage.  If the input is
    outside the supported calendar range or no further covered session exists,
    return ``None`` rather than guessing.
    """
    value = _as_date(day)
    if value is None or value < CALENDAR_MIN_DATE or value > CALENDAR_MAX_DATE:
        return None
    current = value + timedelta(days=1)
    while current <= CALENDAR_MAX_DATE:
        if is_session(current):
            return current
        current += timedelta(days=1)
    return None


def previous_session(day: date) -> Optional[date]:
    """Return the exact previous trading session before ``day`` within coverage."""
    value = _as_date(day)
    if value is None or value < CALENDAR_MIN_DATE or value > CALENDAR_MAX_DATE:
        return None
    current = value - timedelta(days=1)
    while current >= CALENDAR_MIN_DATE:
        if is_session(current):
            return current
        current -= timedelta(days=1)
    return None

def timestamp_session_date(value) -> Optional[date]:
    """Return the Asia/Shanghai natural date for a timezone-aware timestamp.

    Timestamps without timezone information cannot be placed on an exchange
    date reliably and return ``None``.
    """
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value or "").strip()
        if not text:
            return None
        if text.endswith("Z") or text.endswith("z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(SHANGHAI_TZ).date()
