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
    """涨停板明细数据仓库"""

    def __init__(self, session: Session):
        self.session = session

    def save_from_dataframe(self, df: pd.DataFrame, trade_date: Date) -> int:
        """从 AKShare 返回的 DataFrame 写入涨停板数据（幂等 upsert）。返回写入记录数。"""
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
        """获取指定日期的全部涨停板记录"""
        return (
            self.session.query(DailyLimitUp)
            .filter(DailyLimitUp.trade_date == trade_date)
            .all()
        )

    def get_limit_up_codes(self, trade_date: Date) -> set:
        """获取指定日期的涨停股票代码集合"""
        rows = (
            self.session.query(DailyLimitUp.stock_code)
            .filter(DailyLimitUp.trade_date == trade_date)
            .all()
        )
        return {row[0] for row in rows}

    def has_data(self, trade_date: Date) -> bool:
        """检查指定日期是否有数据"""
        return (
            self.session.query(DailyLimitUp)
            .filter(DailyLimitUp.trade_date == trade_date)
            .first() is not None
        )

    def get_count(self) -> int:
        """获取表中总记录数"""
        return self.session.query(DailyLimitUp).count()

    def get_recent(self, limit: int = 50) -> List[DailyLimitUp]:
        """获取最近 N 条记录，按日期降序"""
        from sqlalchemy import desc
        return (
            self.session.query(DailyLimitUp)
            .order_by(desc(DailyLimitUp.trade_date))
            .limit(limit)
            .all()
        )

    # ---- 辅助方法 ----
    @staticmethod
    def _safe_str(row: pd.Series, candidates: list[str]) -> Optional[str]:
        for col in candidates:
            if col in row.index and pd.notna(row[col]):
                return str(row[col]).strip()
        return None

    @staticmethod
    def _safe_float(row: pd.Series, candidates: list[str]) -> Optional[float]:
        for col in candidates:
            if col in row.index and pd.notna(row[col]):
                try:
                    return float(row[col])
                except (ValueError, TypeError):
                    continue
        return None

    @staticmethod
    def _safe_int(row: pd.Series, candidates: list[str]) -> Optional[int]:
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
