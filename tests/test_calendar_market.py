"""app/utils/market_calendar.py 纯交易日历测试。"""

import ast
from datetime import date, datetime, timezone, timedelta
from pathlib import Path

from app.utils.market_calendar import (
    CALENDAR_MAX_DATE,
    CALENDAR_MIN_DATE,
    is_session,
    next_session,
    previous_session,
    timestamp_session_date,
)


def test_weekday_and_weekend_sessions():
    assert is_session(date(2025, 1, 3)) is True  # Friday
    assert is_session(date(2025, 1, 4)) is False  # Saturday
    assert next_session(date(2025, 1, 3)) == date(2025, 1, 6)
    assert previous_session(date(2025, 1, 6)) == date(2025, 1, 3)
    assert next_session(date(2025, 1, 4)) == date(2025, 1, 6)


def test_long_holiday_spring_festival_and_national_day():
    # 2026 Spring Festival: Feb 16-20 and Feb 23 are holidays
    assert next_session(date(2026, 2, 13)) == date(2026, 2, 24)
    assert previous_session(date(2026, 2, 24)) == date(2026, 2, 13)
    # 2025 National Day: Oct 1-8 are holidays
    assert next_session(date(2025, 9, 30)) == date(2025, 10, 9)
    assert previous_session(date(2025, 10, 9)) == date(2025, 9, 30)
    assert is_session(date(2026, 2, 23)) is False
    assert is_session(date(2025, 10, 8)) is False


def test_coverage_bounds_do_not_guess():
    assert CALENDAR_MIN_DATE == date(2025, 1, 1)
    assert CALENDAR_MAX_DATE == date(2027, 12, 31)
    assert next_session(date(2024, 12, 31)) is None
    assert previous_session(date(2025, 1, 1)) is None
    assert previous_session(date(2025, 1, 2)) is None
    assert next_session(date(2027, 12, 31)) is None
    assert previous_session(date(2028, 1, 4)) is None
    assert is_session(date(2024, 12, 31)) is False
    assert is_session(date(2028, 1, 3)) is False


def test_holiday_override_file(tmp_path, monkeypatch):
    override = tmp_path / "holidays.json"
    override.write_text('["2026-03-02"]', encoding="utf-8")  # Monday
    monkeypatch.setenv("HUB_HOLIDAY_FILE", str(override))
    assert is_session(date(2026, 3, 2)) is False
    assert next_session(date(2026, 2, 27)) == date(2026, 3, 3)
    assert previous_session(date(2026, 3, 3)) == date(2026, 2, 27)


def test_timestamp_shanghai_natural_date():
    assert timestamp_session_date("2026-12-08T18:00:00Z") == date(2026, 12, 9)
    assert timestamp_session_date("2026-12-08T16:00:00+08:00") == date(2026, 12, 8)
    assert timestamp_session_date(datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc)) == date(2026, 12, 9)
    # naive timestamp cannot be placed reliably
    assert timestamp_session_date("2026-12-08T16:00:00") is None


def test_market_calendar_is_pure_and_does_not_import_models():
    tree = ast.parse(Path("app/utils/market_calendar.py").read_text(encoding="utf-8"))
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert not any(name.startswith("app.models") for name in imported)
    assert not any(name.startswith("app.repository") for name in imported)
