"""
交易日期工具函数。
提供 find_last_trading_day 和 get_next_trading_day 两个共享工具，
供 pipeline、label_builder、tracker 等模块统一使用。
"""

from datetime import date, timedelta
from typing import Optional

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


def get_next_trading_day(session: Session, reference_date: date, max_lookahead: int = 20) -> Optional[date]:
    """
    查找 reference_date 之后的下一个可用交易日。
    在 daily_limit_up 表中搜索，最多前瞻 max_lookahead 个日历日。

    从 10 天扩展到 20 天，覆盖春节/国庆等最长假期场景。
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
