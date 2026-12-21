"""Pure rolling focus monitor rules shared with Go's indicators.EvaluateRolling."""

from __future__ import annotations

import bisect
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

VERSION_ROLLING_V1 = "focus.rolling.v1"
DEFAULT_HOLD_DAYS = 10
DEFAULT_SHORT_DAYS = 5
DEFAULT_SHORT_GAIN = 20.0
DEFAULT_LONG_DAYS = 10
DEFAULT_LONG_GAIN = 30.0


@dataclass(frozen=True)
class FocusRules:
    hold_days: int = DEFAULT_HOLD_DAYS
    gains: tuple[tuple[int, float], ...] = (
        (DEFAULT_SHORT_DAYS, DEFAULT_SHORT_GAIN),
        (DEFAULT_LONG_DAYS, DEFAULT_LONG_GAIN),
    )
    rule_version: str = VERSION_ROLLING_V1


DEFAULT_FOCUS_RULES = FocusRules()


class FocusWindow(dict):
    """Mapping/attribute compatible window result with Go model.FocusWindow fields."""

    def __init__(self, last_trigger_date: str = "", expires_on: str = "", trigger_reason: str = ""):
        super().__init__(
            last_trigger_date=last_trigger_date,
            expires_on=expires_on,
            trigger_reason=trigger_reason,
        )

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    @property
    def last_trigger_date(self) -> str:
        return self["last_trigger_date"]

    @property
    def expires_on(self) -> str:
        return self["expires_on"]

    @property
    def trigger_reason(self) -> str:
        return self["trigger_reason"]


def _env_int(environ: Mapping[str, str], key: str, default: int) -> int:
    raw = str(environ.get(key, "")).strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _env_float(environ: Mapping[str, str], key: str, default: float) -> float:
    raw = str(environ.get(key, "")).strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def rules_from_env(environ: Optional[Mapping[str, str]] = None) -> FocusRules:
    """Build FocusRules from HUB_* environment variables with canonical defaults."""
    env = os.environ if environ is None else environ
    return FocusRules(
        hold_days=_env_int(env, "HUB_FOCUS_DAYS", DEFAULT_HOLD_DAYS),
        gains=(
            (_env_int(env, "HUB_SHORT_DAYS", DEFAULT_SHORT_DAYS), _env_float(env, "HUB_SHORT_GAIN_PCT", DEFAULT_SHORT_GAIN)),
            (_env_int(env, "HUB_LONG_DAYS", DEFAULT_LONG_DAYS), _env_float(env, "HUB_LONG_GAIN_PCT", DEFAULT_LONG_GAIN)),
        ),
        rule_version=VERSION_ROLLING_V1,
    )


def _coerce_rules(rules: Any) -> FocusRules:
    if rules is None:
        return rules_from_env()
    if isinstance(rules, FocusRules):
        return normalize_rules(rules)
    if isinstance(rules, Mapping):
        hold = rules.get("hold_days", rules.get("hold", rules.get("focus_days", DEFAULT_HOLD_DAYS)))
        gain = rules.get("gains")
        if gain is None:
            gain = (
                (rules.get("short_days", DEFAULT_SHORT_DAYS), rules.get("short_gain", rules.get("short_gain_pct", DEFAULT_SHORT_GAIN))),
                (rules.get("long_days", DEFAULT_LONG_DAYS), rules.get("long_gain", rules.get("long_gain_pct", DEFAULT_LONG_GAIN))),
            )
        return normalize_rules(
            FocusRules(
                hold_days=int(hold),
                gains=tuple((int(d), float(p)) for d, p in gain),
                rule_version=str(rules.get("rule_version", VERSION_ROLLING_V1)),
            )
        )
    if hasattr(rules, "hold_days") and hasattr(rules, "gains"):
        return normalize_rules(
            FocusRules(
                hold_days=int(rules.hold_days),
                gains=tuple((int(d), float(p)) for d, p in rules.gains),
                rule_version=str(getattr(rules, "rule_version", VERSION_ROLLING_V1)),
            )
        )
    return rules_from_env()


def normalize_rules(rules: FocusRules) -> FocusRules:
    hold = int(rules.hold_days)
    if hold <= 0:
        hold = DEFAULT_HOLD_DAYS
    gains = tuple((int(d), float(p)) for d, p in rules.gains)
    if not gains:
        gains = DEFAULT_FOCUS_RULES.gains
    version = rules.rule_version or VERSION_ROLLING_V1
    return FocusRules(hold_days=hold, gains=gains, rule_version=version)


def _field(obj: Any, *names: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj:
                return obj[name]
        return default
    for name in names:
        if hasattr(obj, name):
            return getattr(obj, name)
    for name in names:
        camel = "".join(part.capitalize() if i else part for i, part in enumerate(name.split("_")))
        if hasattr(obj, camel):
            return getattr(obj, camel)
    return default


def _to_iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _normalize_trading_days(trading_days: Iterable[Any]) -> list[str]:
    days = sorted({_to_iso(day) for day in (trading_days or []) if str(day).strip()})
    return days


def _weekday_prev(day: str) -> str:
    value = date.fromisoformat(day) - timedelta(days=1)
    while value.weekday() >= 5:
        value -= timedelta(days=1)
    return value.isoformat()


def _weekday_next(day: str) -> str:
    value = date.fromisoformat(day) + timedelta(days=1)
    while value.weekday() >= 5:
        value += timedelta(days=1)
    return value.isoformat()


def _prev_trading(day: str, days: list[str]) -> str:
    pos = bisect.bisect_left(days, day)
    if pos > 0:
        return days[pos - 1]
    if days and day <= days[0]:
        return _weekday_prev(day)
    return _weekday_prev(day)


def _next_trading(day: str, days: list[str]) -> str:
    pos = bisect.bisect_right(days, day)
    if pos < len(days):
        return days[pos]
    return _weekday_next(day)


def _window(days: list[str], trigger_day: str, reason: str, hold: int) -> FocusWindow:
    current = trigger_day
    for _ in range(hold):
        current = _next_trading(current, days)
    return FocusWindow(last_trigger_date=trigger_day, expires_on=current, trigger_reason=reason)


def evaluate_rolling(
    trade_date: str,
    rules: Optional[FocusRules],
    trading_days: Iterable[Any],
    signals: Iterable[Any],
    bars: Iterable[Any],
    adjustments: Iterable[Any],
) -> dict[str, FocusWindow]:
    """Evaluate rolling focus membership purely from explicit values.

    The algorithm mirrors Go indicators.EvaluateRolling, including signal lookback,
    adjusted cumulative gains and deduplicated trigger dates.
    """
    resolved = _coerce_rules(rules)
    days_master = _normalize_trading_days(trading_days)
    date_str = _to_iso(trade_date)
    if date_str not in days_master:
        bisect.insort(days_master, date_str)
    max_gain = max((d for d, _ in resolved.gains), default=0)
    length = max(1, resolved.hold_days + max_gain + 1)
    days: list[str] = []
    current = date_str
    for _ in range(length):
        days.append(current)
        current = _prev_trading(current, days_master)
    days.reverse()
    idx = {day: i for i, day in enumerate(days)}

    result: dict[str, FocusWindow] = {}

    def put(code: str, day: str, reason: str) -> None:
        i = idx.get(day)
        if i is None or i < max_gain:
            return
        existing = result.get(code)
        if existing is None or day > existing["last_trigger_date"]:
            result[code] = _window(days_master, day, reason, resolved.hold_days)

    for sig in signals or []:
        put(
            str(_field(sig, "code", "stock_code", default="")),
            _to_iso(_field(sig, "trade_date", "date", default="")),
            str(_field(sig, "reason", default="")),
        )

    adj_map: dict[tuple[str, str], tuple[float, float, float]] = {}
    for adj in adjustments or []:
        day = _to_iso(_field(adj, "trade_date", "date", default=""))
        code = str(_field(adj, "code", "stock_code", default=""))
        adj_map[(day, code)] = (
            float(_field(adj, "dividend", default=0.0) or 0.0),
            float(_field(adj, "new_shares", default=0.0) or 0.0),
            float(_field(adj, "payment", default=0.0) or 0.0),
        )

    normalized_bars = sorted(
        (bars or []),
        key=lambda bar: (_to_iso(_field(bar, "trade_date", "date", default="")), str(_field(bar, "code", "stock_code", default=""))),
    )
    prices: dict[str, list[list[float]]] = {}
    for bar in normalized_bars:
        day = _to_iso(_field(bar, "trade_date", "date", default=""))
        code = str(_field(bar, "code", "stock_code", default=""))
        close = float(_field(bar, "close_price", "close", default=0.0) or 0.0)
        i = idx.get(day)
        if i is None or close <= 0:
            continue
        if code not in prices:
            prices[code] = [[0.0, 0.0] for _ in range(length)]
        row = prices[code]
        row[i][0] = close
        if i > 0 and row[i - 1][0] > 0:
            dividend, new_shares, payment = adj_map.get((day, code), (0.0, 0.0, 0.0))
            base = (row[i - 1][0] - dividend + payment) / (1.0 + new_shares)
            if base > 0:
                row[i][1] = close / base
        if i < max_gain:
            continue
        for gain_days, percent in resolved.gains:
            if gain_days <= 0 or i - gain_days + 1 < 0:
                continue
            gain = 1.0
            for value in row[i - gain_days + 1 : i + 1]:
                gain *= value[1]
            if (gain - 1.0) * 100.0 >= percent - 1e-9:
                put(code, day, f"gain_{gain_days}d")
                break
    return result
