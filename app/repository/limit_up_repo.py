"""
涨停板数据访问仓库。
提供涨停板明细的查询和写入操作。
"""

import json
import re
from dataclasses import dataclass
from datetime import date as Date, datetime
from typing import List, Optional

import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.orm import DailyLimitUp
from app.models.database import upsert


@dataclass(frozen=True)
class LimitUpObservation:
    """Resolved limit-up pool observation for one target trade date.

    ``complete`` is True only when the target date has an authoritative
    complete observation (a complete published ``hub_current`` limit_up
    snapshot, including a complete empty pool, or legacy exact-next-day
    ``daily_limit_up`` rows used only as compatibility evidence).
    When ``complete`` is False, ``codes`` must not be treated as an empty pool.
    """

    trade_date: Date
    complete: bool
    codes: Optional[frozenset]
    source: str
    reason: str
    known: bool = False
    legacy: bool = False
    available_at: Optional[str] = None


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
            stock_code = self._safe_str(row, ["代码", "stock_code"])
            stock_name = self._safe_str(row, ["名称", "stock_name"]) or ""

            if not stock_code:
                continue

            values = {
                "trade_date": trade_date,
                "stock_code": stock_code,
                "stock_name": stock_name,
                "limit_up_time": self._safe_str(row, ["首次封板时间", "limit_up_time"]),
                "limit_up_rank": self._safe_int(row, ["连板数", "limit_up_rank"]),
                "seal_amount": self._safe_float(row, ["封单金额", "封板资金", "seal_amount"]),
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

    def get_limit_up_observation(self, trade_date: Date) -> LimitUpObservation:
        """
        解析指定目标日的涨停池观测。

        优先读取已发布且质量完整的 hub_current(limit_up) 快照（通过
        hub_snapshots 校验），完整空池同样有效。目标日在快照清单中存在但
        非当前完整版本（缺失当前指针、partial/failed、payload 非法）时返回
        不完整观测，绝不回退到旧表或猜成空池。只有完全没有任何快照清单记录
        的旧库日期，才允许用 daily_limit_up 在精确目标日已有的记录作为兼容
        证据；旧表无记录仍为未知。
        """
        day_str = trade_date.isoformat()
        tables = {
            row[0]
            for row in self.session.execute(
                text(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='table' AND name IN ('hub_current','hub_snapshots','daily_limit_up')"
                )
            ).fetchall()
        }

        if "hub_current" in tables and "hub_snapshots" in tables:
            current = self.session.execute(
                text(
                    "SELECT s.snapshot_id, s.quality, s.payload_json, s.available_at "
                    "FROM hub_current c "
                    "JOIN hub_snapshots s "
                    "  ON s.dataset = c.dataset "
                    " AND s.trade_date = c.trade_date "
                    " AND s.snapshot_id = c.snapshot_id "
                    "WHERE c.dataset = 'limit_up' AND c.trade_date = :d"
                ),
                {"d": day_str},
            ).mappings().first()
            if current is not None:
                available_at = current.get("available_at")
                snapshot_id = current.get("snapshot_id")
                quality = str(current.get("quality") or "").strip().lower()
                if quality != "complete":
                    return LimitUpObservation(
                        trade_date=trade_date,
                        complete=False,
                        codes=None,
                        source="hub_current",
                        reason=f"snapshot_quality_{quality or 'missing'}",
                        known=True,
                        available_at=available_at,
                    )
                if not self._has_timezone(available_at):
                    return LimitUpObservation(
                        trade_date=trade_date,
                        complete=False,
                        codes=None,
                        source="hub_current",
                        reason="invalid_available_at_timezone",
                        known=True,
                        available_at=available_at,
                    )
                parsed = self._parse_limit_up_payload(current.get("payload_json"))
                if parsed is None:
                    return LimitUpObservation(
                        trade_date=trade_date,
                        complete=False,
                        codes=None,
                        source="hub_current",
                        reason=f"invalid_or_non_final_payload:{snapshot_id}",
                        known=True,
                        available_at=available_at,
                    )
                return LimitUpObservation(
                    trade_date=trade_date,
                    complete=True,
                    codes=frozenset(parsed),
                    source="hub_current",
                    reason="complete_snapshot",
                    known=True,
                    available_at=available_at,
                )

        if "hub_current" in tables:
            dangling = self.session.execute(
                text(
                    "SELECT 1 FROM hub_current "
                    "WHERE dataset = 'limit_up' AND trade_date = :d LIMIT 1"
                ),
                {"d": day_str},
            ).first()
            if dangling is not None:
                return LimitUpObservation(
                    trade_date=trade_date,
                    complete=False,
                    codes=None,
                    source="hub_current",
                    reason="current_snapshot_unresolved",
                    known=True,
                )

        if "hub_snapshots" in tables:
            exists = self.session.execute(
                text(
                    "SELECT 1 FROM hub_snapshots "
                    "WHERE dataset = 'limit_up' AND trade_date = :d LIMIT 1"
                ),
                {"d": day_str},
            ).first()
            if exists is not None:
                return LimitUpObservation(
                    trade_date=trade_date,
                    complete=False,
                    codes=None,
                    source="hub_snapshots",
                    reason="snapshot_not_current",
                    known=True,
                )

        # Legacy SQLite compatibility path: only exact target-day rows count as
        # evidence.  Absence of rows is unknown, never a real negative pool.
        if "daily_limit_up" not in tables:
            return LimitUpObservation(
                trade_date=trade_date,
                complete=False,
                codes=None,
                source="none",
                reason="no_observation_table",
                known=False,
            )
        legacy_codes = self.get_limit_up_codes(trade_date)
        if legacy_codes:
            return LimitUpObservation(
                trade_date=trade_date,
                complete=True,
                codes=frozenset(legacy_codes),
                source="daily_limit_up",
                reason="legacy_exact_target_rows",
                known=True,
                legacy=True,
            )
        return LimitUpObservation(
            trade_date=trade_date,
            complete=False,
            codes=None,
            source="none",
            reason="no_target_observation",
            known=False,
        )

    @staticmethod
    def _has_timezone(value) -> bool:
        if value is None:
            return False
        text = str(value).strip()
        if not text:
            return False
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return False
        return parsed.tzinfo is not None and parsed.utcoffset() is not None

    @staticmethod
    def _parse_limit_up_payload(payload_json) -> Optional[set]:
        """Validate snapshot payload_json.codes as an array of six-digit codes."""
        if payload_json is None:
            return None
        try:
            payload = json.loads(payload_json) if isinstance(payload_json, str) else payload_json
        except (TypeError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        # Explicitly non-final intraday pool snapshots cannot label close samples.
        # Older/historical close manifests without the field remain compatible.
        if payload.get("is_final") is False:
            return None
        codes = payload.get("codes")
        if not isinstance(codes, list):
            return None
        normalized = set()
        for item in codes:
            if not isinstance(item, (str, int)):
                return None
            code = str(item).strip()
            if not re.fullmatch(r"\d{6}", code):
                return None
            normalized.add(code)
        return normalized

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
