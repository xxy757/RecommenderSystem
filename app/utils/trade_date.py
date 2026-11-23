"""
交易日期工具函数。
提供 find_last_trading_day 和 get_next_trading_day 两个共享工具，
供 pipeline、label_builder、tracker 等模块统一使用。
"""

from datetime import date, datetime, timedelta
from typing import Optional, Tuple

from sqlalchemy.orm import Session
from sqlalchemy import text

from app.models.orm import DailyLimitUp


def find_last_trading_day(session: Session, reference_date: date, max_backtrack: int = 14) -> date:
    """
    回溯查找最近一个交易日。
    在 daily_limit_up 表中搜索，最多回溯 max_backtrack 个日历日。
    如果找不到则回退到 reference_date - 1 天。

    解决周一丢失周五推荐跟踪的问题。
    """
    for offset in range(1, max_backtrack + 1):
        candidate = reference_date - timedelta(days=offset)
        exists = (
            session.query(DailyLimitUp)
            .filter(DailyLimitUp.trade_date == candidate)
            .first()
        )
        if exists is not None:
            return candidate

    return reference_date - timedelta(days=1)


def get_next_trading_day(session: Session, reference_date: date, max_lookahead: int = 10) -> Optional[date]:
    """
    查找 reference_date 之后的下一个可用交易日。
    在 daily_limit_up 表中搜索，最多前瞻 max_lookahead 个日历日。

    默认 10 天：足够跨越春节/国庆长假，但不会把数据缺口另一端（例如缺了
    9 个交易日后的日期）误当成 T+1。超出窗口返回 None，标签保持未标注，
    而不是用几周后的行情打标。
    """
    for offset in range(1, max_lookahead + 1):
        candidate = reference_date + timedelta(days=offset)
        row = (
            session.query(DailyLimitUp)
            .filter(DailyLimitUp.trade_date == candidate)
            .first()
        )
        if row is not None:
            return candidate

    for offset in range(1, max_lookahead + 1):
        candidate = reference_date + timedelta(days=offset)
        result = session.execute(
            text("SELECT 1 FROM daily_sentiment WHERE trade_date = :d"),
            {"d": candidate},
        ).first()
        if result:
            return candidate

    return None


def validate_pipeline_date(
    target_date: date,
    earliest_time: str = "15:00",
    max_age_days: int = 30,
) -> Tuple[bool, Optional[str]]:
    """
    校验日期是否适合执行流水线。

    规则：
    1. 不能是未来日期
    2. 不能是周末
    3. 如果是今天，必须已过 earliest_time（默认15:00收盘后）
    4. 超过 max_age_days 的旧日期给出警告但仍允许

    入参:
        target_date: 目标交易日期。
        earliest_time: 当天最早可运行时间，格式 "HH:MM"。
        max_age_days: 允许的最大日期跨度（天）。

    返回值:
        Tuple[bool, Optional[str]]: (是否有效, 错误/警告信息)。
    """
    today = date.today()
    now = datetime.now()

    if target_date > today:
        return False, f"不能使用未来日期 {target_date}，请选择今天或之前的交易日"

    if target_date.weekday() >= 5:
        weekday_name = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][target_date.weekday()]
        return False, f"{target_date} 是{weekday_name}，请选择工作日"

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
    - 工作日且已过15:00 → 返回今天
    - 工作日但未到15:00 → 返回前一个工作日
    - 周末 → 返回上周五

    返回值:
        date: 有效的交易日。
    """
    today = date.today()
    now = datetime.now()
    hour, minute = 15, 0

    if today.weekday() >= 5:
        return today - timedelta(days=today.weekday() - 4)

    market_close = datetime(today.year, today.month, today.day, hour, minute)
    if now < market_close:
        offset = 3 if today.weekday() == 0 else 1
        return today - timedelta(days=offset)

    return today
