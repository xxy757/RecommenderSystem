"""
涨停板数据访问仓库。
提供涨停板明细的查询和写入操作。
"""

from datetime import date as Date
from typing import List, Optional

import pandas as pd
from sqlalchemy.orm import Session

from app.models.orm import DailyLimitUp
from app.models.database import upsert


class LimitUpRepository:
    """
    涨停板明细数据仓库。

    函数作用:
        封装涨停板数据的数据库访问操作，包括涨停记录的增删改查。

    入参:
        session: SQLAlchemy会话对象。

    返回值:
        无直接返回值，通过实例方法返回查询或操作结果。
    """

    def __init__(self, session: Session):
        """
        初始化涨停板仓库。

        函数作用:
            创建LimitUpRepository实例，关联数据库会话。

        入参:
            session: SQLAlchemy会话对象，用于执行数据库操作。

        返回值:
            无。
        """
        self.session = session

    def save_from_dataframe(self, df: pd.DataFrame, trade_date: Date) -> int:
        """
        从AKShare返回的DataFrame写入涨停板数据。

        函数作用:
            将AKShare获取的涨停板数据解析后写入数据库，使用upsert策略保证幂等性。

        入参:
            df: AKShare返回的涨停板数据DataFrame，包含股票代码、名称、封板时间等字段。
            trade_date: 交易日期。

        返回值:
            int: 写入的记录数量。
        """
        if df is None or df.empty:
            return 0

        count = 0
        for _, row in df.iterrows():
            stock_code = str(row.get("代码", row.get("stock_code", ""))).strip()
            stock_name = str(row.get("名称", row.get("stock_name", ""))).strip()

            if not stock_code:
                continue

            values = {
                "trade_date": trade_date,
                "stock_code": stock_code,
                "stock_name": stock_name,
                "limit_up_time": self._safe_str(row, ["首次封板时间", "limit_up_time"]),
                "limit_up_rank": self._safe_int(row, ["连板数", "limit_up_rank"]),
                "seal_amount": self._safe_float(row, ["封单金额", "seal_amount"]),
                "turn_over": self._safe_float(row, ["换手率", "turn_over"]),
                "float_market_cap": self._safe_float(row, ["流通市值", "float_market_cap"]),
                "sector": self._safe_str(row, ["所属行业", "sector"]),
                "open_price": self._safe_float(row, ["open", "open_price"]),
                "close_price": self._safe_float(row, ["close", "close_price", "最新价"]),
                "high_price": self._safe_float(row, ["high", "high_price"]),
                "low_price": self._safe_float(row, ["low", "low_price"]),
                "pre_close": self._safe_float(row, ["pre_close"]),
                "volume": self._safe_float(row, ["volume", "成交量"]),
                "amount": self._safe_float(row, ["amount", "成交额"]),
            }
            upsert(self.session, DailyLimitUp, values, ["trade_date", "stock_code"])
            count += 1

        return count

    def get_by_date(self, trade_date: Date) -> List[DailyLimitUp]:
        """
        获取指定日期的全部涨停板记录。

        函数作用:
            查询指定交易日期的所有涨停板数据。

        入参:
            trade_date: 目标交易日期。

        返回值:
            List[DailyLimitUp]: 该日期的涨停板记录列表。
        """
        return (
            self.session.query(DailyLimitUp)
            .filter(DailyLimitUp.trade_date == trade_date)
            .all()
        )

    def get_limit_up_codes(self, trade_date: Date) -> set:
        """
        获取指定日期的涨停股票代码集合。

        函数作用:
            查询指定日期涨停的所有股票代码，用于标签构建时判断T+1是否涨停。

        入参:
            trade_date: 目标交易日期。

        返回值:
            set: 涨停股票代码集合。
        """
        rows = (
            self.session.query(DailyLimitUp.stock_code)
            .filter(DailyLimitUp.trade_date == trade_date)
            .all()
        )
        return {row[0] for row in rows}

    def has_data(self, trade_date: Date) -> bool:
        """
        检查指定日期是否有涨停数据。

        函数作用:
            快速检查指定日期是否存在涨停记录，用于判断是否为有效交易日。

        入参:
            trade_date: 目标交易日期。

        返回值:
            bool: 存在涨停记录返回True，否则返回False。
        """
        return (
            self.session.query(DailyLimitUp)
            .filter(DailyLimitUp.trade_date == trade_date)
            .first() is not None
        )

    def get_count(self) -> int:
        """
        获取表中总记录数。

        函数作用:
            统计daily_limit_up表中的总记录数量。

        入参:
            无。

        返回值:
            int: 表中总记录数。
        """
        return self.session.query(DailyLimitUp).count()

    def get_recent(self, limit: int = 50) -> List[DailyLimitUp]:
        """
        获取最近N条记录。

        函数作用:
            按日期降序获取最近的涨停板记录。

        入参:
            limit: 返回记录数量限制，默认为50。

        返回值:
            List[DailyLimitUp]: 按日期降序的涨停板记录列表。
        """
        from sqlalchemy import desc
        return (
            self.session.query(DailyLimitUp)
            .order_by(desc(DailyLimitUp.trade_date))
            .limit(limit)
            .all()
        )

    @staticmethod
    def _safe_str(row: pd.Series, candidates: list[str]) -> Optional[str]:
        """
        安全地从DataFrame行中获取字符串值。

        函数作用:
            按优先级尝试从多个候选列名中获取字符串值。

        入参:
            row: DataFrame行数据。
            candidates: 候选列名列表，按优先级排序。

        返回值:
            str或None: 找到的值字符串或None。
        """
        for col in candidates:
            if col in row.index and pd.notna(row[col]):
                return str(row[col]).strip()
        return None

    @staticmethod
    def _safe_float(row: pd.Series, candidates: list[str]) -> Optional[float]:
        """
        安全地从DataFrame行中获取浮点数值。

        函数作用:
            按优先级尝试从多个候选列名中获取浮点数值。

        入参:
            row: DataFrame行数据。
            candidates: 候选列名列表，按优先级排序。

        返回值:
            float或None: 找到的浮点数值或None。
        """
        for col in candidates:
            if col in row.index and pd.notna(row[col]):
                try:
                    return float(row[col])
                except (ValueError, TypeError):
                    continue
        return None

    @staticmethod
    def _safe_int(row: pd.Series, candidates: list[str]) -> Optional[int]:
        """
        安全地从DataFrame行中获取整数值。

        函数作用:
            按优先级尝试从多个候选列名中获取整数值，支持浮点数自动取整。

        入参:
            row: DataFrame行数据。
            candidates: 候选列名列表，按优先级排序。

        返回值:
            int或None: 找到的整数值或None。
        """
        for col in candidates:
            if col not in row.index:
                continue
            val = row[col]
            if pd.isna(val):
                continue
            try:
                return int(val)
            except (ValueError, TypeError):
                try:
                    return round(float(val))
                except (ValueError, TypeError):
                    continue
        return None
