"""
交易日期工具函数。
交易日定位统一走交易所日历（app.utils.market_calendar），
不再从数据库中有记录的日期推断 T+1 或前一交易日。
"""

import json
import re
from datetime import date, datetime, timedelta
from typing import Optional, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.utils.market_calendar import (
    CALENDAR_MAX_DATE,
    CALENDAR_MIN_DATE,
    is_session,
    next_session,
    previous_session,
)


def find_last_trading_day(session: Session, reference_date: date, max_backtrack: int = 14) -> date:
    """
    返回 reference_date 之前最近的交易日。

    使用交易所日历精确回溯，不查询数据表；超出日历覆盖范围时保留旧的
    自然日回退行为（调用方需自行判断覆盖范围）。
    """
    prev = previous_session(reference_date)
    if prev is not None:
        return prev
    return reference_date - timedelta(days=1)


def _has_limit_up_observation(session: Session, target_date: date) -> bool:
    """Check exact target-day limit-up observation availability.

    Complete ``hub_current`` snapshots (including complete empty pools) are
    authoritative.  A target date with any snapshot manifest record but no
    complete current publication is unknown, never legacy-negative.  Only a
    DB with no manifest record for that target date may use exact-day
    ``daily_limit_up`` rows as compatibility evidence.
    """
    day_str = target_date.isoformat()
    tables = {
        row[0]
        for row in session.execute(
            text(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name IN ('hub_current','hub_snapshots','daily_limit_up')"
            )
        ).fetchall()
    }
    if "hub_current" in tables and "hub_snapshots" in tables:
        current = session.execute(
            text(
                "SELECT s.quality, s.payload_json FROM hub_current c "
                "JOIN hub_snapshots s ON s.dataset=c.dataset "
                " AND s.trade_date=c.trade_date AND s.snapshot_id=c.snapshot_id "
                "WHERE c.dataset='limit_up' AND c.trade_date=:d"
            ),
            {"d": day_str},
        ).first()
        if current is not None:
            quality = str(current[0] or "").strip().lower()
            if quality != "complete":
                return False
            avail = session.execute(
                text(
                    "SELECT s.available_at FROM hub_current c "
                    "JOIN hub_snapshots s ON s.dataset=c.dataset "
                    " AND s.trade_date=c.trade_date AND s.snapshot_id=c.snapshot_id "
                    "WHERE c.dataset='limit_up' AND c.trade_date=:d"
                ),
                {"d": day_str},
            ).first()
            if avail is None or avail[0] is None:
                return False
            avail_text = str(avail[0]).strip()
            if avail_text.endswith(("Z", "z")):
                avail_text = avail_text[:-1] + "+00:00"
            try:
                parsed_avail = datetime.fromisoformat(avail_text)
            except ValueError:
                return False
            if parsed_avail.tzinfo is None or parsed_avail.utcoffset() is None:
                return False
            try:
                payload = json.loads(current[1]) if isinstance(current[1], str) else current[1]
            except (TypeError, ValueError):
                return False
            if isinstance(payload, dict) and payload.get("is_final") is False:
                return False
            codes = payload.get("codes") if isinstance(payload, dict) else None
            if not isinstance(codes, list):
                return False
            for item in codes:
                if not isinstance(item, (str, int)) or not re.fullmatch(r"\d{6}", str(item).strip()):
                    return False
            return True
    if "hub_current" in tables:
        dangling = session.execute(
            text(
                "SELECT 1 FROM hub_current "
                "WHERE dataset='limit_up' AND trade_date=:d LIMIT 1"
            ),
            {"d": day_str},
        ).first()
        if dangling is not None:
            return False
    if "hub_snapshots" in tables:
        exists = session.execute(
            text(
                "SELECT 1 FROM hub_snapshots "
                "WHERE dataset='limit_up' AND trade_date=:d LIMIT 1"
            ),
            {"d": day_str},
        ).first()
        if exists is not None:
            return False
    if "daily_limit_up" not in tables:
        return False
    return bool(
        session.execute(
            text(
                "SELECT 1 FROM daily_limit_up WHERE trade_date=:d LIMIT 1"
            ),
            {"d": day_str},
        ).first()
    )


def get_next_trading_day(session: Session, reference_date: date, max_lookahead: int = 10) -> Optional[date]:
    """
    返回 reference_date 的精确下一交易日（日历相邻日 + 目标日观测覆盖）。

    仅使用交易日历定位下一交易日，并检查该精确目标日是否有可用的涨停
    观测；无观测或快照不完整/失败时返回 None，不跳到其他有记录的日期。
    """
    target = next_session(reference_date)
    if target is None:
        return None
    if not _has_limit_up_observation(session, target):
        return None
    return target


def validate_pipeline_date(
    target_date: date,
    earliest_time: str = "15:00",
    max_age_days: int = 30,
) -> Tuple[bool, Optional[str]]:
    """
    校验日期是否适合执行流水线。

    规则：
    1. 不能是未来日期
    2. 不能是周末或已知休市日
    3. 如果是今天，必须已过 earliest_time（默认15:00收盘后）
    4. 超过 max_age_days 的旧日期给出警告但仍允许
    """
    today = date.today()
    now = datetime.now()

    if target_date > today:
        return False, f"不能使用未来日期 {target_date}，请选择今天或之前的交易日"

    if target_date.weekday() >= 5:
        weekday_name = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][target_date.weekday()]
        return False, f"{target_date} 是{weekday_name}，请选择工作日"

    if CALENDAR_MIN_DATE <= target_date <= CALENDAR_MAX_DATE and not is_session(target_date):
        return False, f"{target_date} 是交易所休市日，请选择交易日"

    if target_date == today:
        hour, minute = map(int, earliest_time.split(":"))
        market_close = datetime(today.year, today.month, today.day, hour, minute)
        if now < market_close:
            return False, f"今天 {target_date} 尚未收盘（需等到 {earliest_time}），请收盘后再运行"

    if (today - target_date).days > max_age_days:
        return True, f"⚠ 日期 {target_date} 距今超过 {max_age_days} 天，数据可能不完整"

    return True, None


def get_effective_trade_date() -> date:
    """
    获取当前有效的交易日。

    规则：
    - 交易日且已过15:00 → 返回今天
    - 交易日但未到15:00 → 返回日历中的前一交易日
    - 周末/休市日 → 返回日历中的前一交易日
    - 超出日历覆盖范围 → 回退到旧的按自然日推算逻辑
    """
    today = date.today()
    now = datetime.now()
    hour, minute = 15, 0

    if CALENDAR_MIN_DATE <= today <= CALENDAR_MAX_DATE:
        if is_session(today):
            market_close = datetime(today.year, today.month, today.day, hour, minute)
            if now >= market_close:
                return today
        prev = previous_session(today)
        if prev is not None:
            return prev

    if today.weekday() >= 5:
        return today - timedelta(days=today.weekday() - 4)

    market_close = datetime(today.year, today.month, today.day, hour, minute)
    if now < market_close:
        offset = 3 if today.weekday() == 0 else 1
        return today - timedelta(days=offset)

    return today
