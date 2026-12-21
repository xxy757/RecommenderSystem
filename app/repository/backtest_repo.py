"""
组合回测与纯模型 A/B 对照数据访问仓库（XUE-20 / F-6 / F-7）。

独占 ``model_ab_track_results`` 与 ``backtest_daily`` 两张表的写入权，
并提供严格按交易日历校验的只读查询方法。
"""

from datetime import date as Date
from typing import Dict, List, Optional, Tuple

from sqlalchemy import desc, text
from sqlalchemy.orm import Session

from app.models.database import upsert
from app.models.orm import (
    BacktestDaily,
    DailyLimitUp,
    ModelABTrackResult,
    ModelPrediction,
    Recommendation,
    StockFeatures,
    TrackResult,
)
from app.utils.market_calendar import is_session, next_session


class BacktestRepository:
    """组合回测与 A/B 对照仓库。"""

    def __init__(self, session: Session):
        self.session = session

    # ------------------------------------------------------------------
    # 写入接口（独占 model_ab_track_results 与 backtest_daily 写入权）
    # ------------------------------------------------------------------

    def save_ab_track_results(self, rows: List[dict]) -> int:
        """幂等写入纯模型 Top-N T+1 跟踪结果。"""
        count = 0
        for r in rows:
            rec_date = r["rec_date"]
            track_date = r["track_date"]
            if not is_session(rec_date) or next_session(rec_date) != track_date:
                continue
            values = {
                "rec_date": rec_date,
                "track_date": track_date,
                "strategy": r["strategy"],
                "stock_code": r["stock_code"],
                "stock_name": r["stock_name"],
                "model_prob": r.get("model_prob"),
                "rank": r.get("rank"),
                "open_price": r.get("open_price"),
                "high_price": r.get("high_price"),
                "close_price": r.get("close_price"),
                "low_price": r.get("low_price"),
                "max_return": r.get("max_return"),
                "close_return": r.get("close_return"),
                "open_max_return": r.get("open_max_return"),
                "open_close_return": r.get("open_close_return"),
                "is_buyable": r.get("is_buyable"),
                "buyability_reason": r.get("buyability_reason"),
                "is_hit": r.get("is_hit"),
            }
            upsert(
                self.session,
                ModelABTrackResult,
                values,
                ["rec_date", "track_date", "strategy", "stock_code"],
            )
            count += 1
        return count

    def save_backtest_daily(self, rows: List[dict]) -> int:
        """幂等写入组合日频回测与双基准净值行。"""
        count = 0
        for r in rows:
            rec_date = r["rec_date"]
            track_date = r["track_date"]
            if not is_session(rec_date) or next_session(rec_date) != track_date:
                continue
            values = {
                "rec_date": rec_date,
                "track_date": track_date,
                "strategy": r["strategy"],
                "cost_bps": float(r.get("cost_bps", 0.0)),
                "total_count": int(r.get("total_count", 0)),
                "buyable_count": int(r.get("buyable_count", 0)),
                "unbuyable_count": int(r.get("unbuyable_count", 0)),
                "hit_count": int(r.get("hit_count", 0)),
                "evaluated_hit_count": int(r.get("evaluated_hit_count", 0)),
                "daily_return": r.get("daily_return"),
                "gross_daily_return": r.get("gross_daily_return"),
                "legacy_close_return": r.get("legacy_close_return"),
                "nav": float(r.get("nav", 1.0)),
                "drawdown": float(r.get("drawdown", 0.0)),
            }
            upsert(
                self.session,
                BacktestDaily,
                values,
                ["rec_date", "track_date", "strategy", "cost_bps"],
            )
            count += 1
        return count

    # ------------------------------------------------------------------
    # 只读查询接口（严格过滤跨日脏行）
    # ------------------------------------------------------------------

    def _table_exists(self, table_name: str) -> bool:
        row = self.session.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name=:name"),
            {"name": table_name},
        ).fetchone()
        return row is not None

    def get_ab_track_results(
        self,
        start_date: Optional[Date] = None,
        end_date: Optional[Date] = None,
        strategy: Optional[str] = None,
    ) -> List[ModelABTrackResult]:
        if not self._table_exists("model_ab_track_results"):
            return []
        q = self.session.query(ModelABTrackResult)
        if start_date is not None:
            q = q.filter(ModelABTrackResult.rec_date >= start_date)
        if end_date is not None:
            q = q.filter(ModelABTrackResult.rec_date <= end_date)
        if strategy is not None:
            q = q.filter(ModelABTrackResult.strategy == strategy)
        rows = q.order_by(ModelABTrackResult.rec_date, ModelABTrackResult.rank).all()
        return [
            r for r in rows
            if is_session(r.rec_date) and next_session(r.rec_date) == r.track_date
        ]

    def get_backtest_daily(
        self,
        start_date: Optional[Date] = None,
        end_date: Optional[Date] = None,
        cost_bps: float = 0.0,
    ) -> List[BacktestDaily]:
        if not self._table_exists("backtest_daily"):
            return []
        q = self.session.query(BacktestDaily).filter(BacktestDaily.cost_bps == float(cost_bps))
        if start_date is not None:
            q = q.filter(BacktestDaily.rec_date >= start_date)
        if end_date is not None:
            q = q.filter(BacktestDaily.rec_date <= end_date)
        rows = q.order_by(BacktestDaily.rec_date, BacktestDaily.strategy).all()
        return [
            r for r in rows
            if is_session(r.rec_date) and next_session(r.rec_date) == r.track_date
        ]

    def get_cached_benchmark_returns(
        self, strategy: str = "benchmark_csi300", cost_bps: float = 0.0
    ) -> Dict[Tuple[Date, Date], float]:
        """读取库内已落盘的基准日收益（如沪深 300），供离线重算复用不丢失。"""
        if not self._table_exists("backtest_daily"):
            return {}
        rows = (
            self.session.query(BacktestDaily)
            .filter(
                BacktestDaily.strategy == strategy,
                BacktestDaily.cost_bps == float(cost_bps),
                BacktestDaily.gross_daily_return.isnot(None),
            )
            .all()
        )
        out: Dict[Tuple[Date, Date], float] = {}
        for r in rows:
            if is_session(r.rec_date) and next_session(r.rec_date) == r.track_date:
                out[(r.rec_date, r.track_date)] = float(r.gross_daily_return)
        return out

    def get_distinct_eval_dates(
        self,
        start_date: Optional[Date] = None,
        end_date: Optional[Date] = None,
    ) -> List[Date]:
        """收集可评估的推荐/预测交易日（按交易日历升序，严格校验下一交易日存在）。"""
        dates = set()
        for model_cls, col in (
            (Recommendation, Recommendation.trade_date),
            (TrackResult, TrackResult.rec_date),
            (ModelPrediction, ModelPrediction.trade_date),
            (ModelABTrackResult, ModelABTrackResult.rec_date),
        ):
            for (d,) in self.session.query(col).distinct().all():
                if d is None:
                    continue
                if start_date is not None and d < start_date:
                    continue
                if end_date is not None and d > end_date:
                    continue
                if is_session(d) and next_session(d) is not None:
                    dates.add(d)
        return sorted(dates)

    def get_track_results_by_rec_date(self, rec_date: Date) -> List[TrackResult]:
        expected = next_session(rec_date)
        if expected is None:
            return []
        return (
            self.session.query(TrackResult)
            .filter(
                TrackResult.rec_date == rec_date,
                TrackResult.track_date == expected,
            )
            .order_by(TrackResult.rec_rank, TrackResult.stock_code)
            .all()
        )

    def get_recommendations_by_date(self, trade_date: Date) -> List[Recommendation]:
        return (
            self.session.query(Recommendation)
            .filter(Recommendation.trade_date == trade_date)
            .order_by(Recommendation.rank, Recommendation.stock_code)
            .all()
        )

    def get_predictions_by_date(self, trade_date: Date) -> List[ModelPrediction]:
        return (
            self.session.query(ModelPrediction)
            .filter(ModelPrediction.trade_date == trade_date)
            .order_by(desc(ModelPrediction.limit_up_prob), ModelPrediction.stock_code)
            .all()
        )

    def get_features_map_by_date(self, trade_date: Date) -> Dict[str, StockFeatures]:
        rows = (
            self.session.query(StockFeatures)
            .filter(StockFeatures.trade_date == trade_date)
            .all()
        )
        return {r.stock_code: r for r in rows}

    def get_limit_up_by_date(self, trade_date: Date) -> List[DailyLimitUp]:
        return (
            self.session.query(DailyLimitUp)
            .filter(DailyLimitUp.trade_date == trade_date)
            .order_by(DailyLimitUp.stock_code)
            .all()
        )

    def get_hub_daily_bars_map(
        self, trade_date: Date, stock_codes: List[str]
    ) -> Dict[str, dict]:
        """若同库存在 Go 发布的 hub_daily_bars，按只读方式读取当日个股日线。"""
        if not stock_codes:
            return {}
        exists = self.session.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name='hub_daily_bars'")
        ).fetchone()
        if not exists:
            return {}

        cols = {
            row[1]
            for row in self.session.execute(text("PRAGMA table_info(hub_daily_bars)")).fetchall()
        }
        code_col = "stock_code" if "stock_code" in cols else ("code" if "code" in cols else None)
        if code_col is None or "trade_date" not in cols:
            return {}

        open_col = "open_price" if "open_price" in cols else ("open" if "open" in cols else None)
        high_col = "high_price" if "high_price" in cols else ("high" if "high" in cols else None)
        low_col = "low_price" if "low_price" in cols else ("low" if "low" in cols else None)
        close_col = "close_price" if "close_price" in cols else ("close" if "close" in cols else None)
        pre_col = "pre_close" if "pre_close" in cols else None
        if not all((open_col, high_col, low_col, close_col)):
            return {}

        select_pre = pre_col if pre_col else "NULL"
        date_str = trade_date.isoformat()
        placeholders = ", ".join(f":c{i}" for i in range(len(stock_codes)))
        params = {"dt": date_str}
        for i, code in enumerate(stock_codes):
            params[f"c{i}"] = code

        sql = text(
            f"SELECT {code_col}, {open_col}, {high_col}, {low_col}, {close_col}, {select_pre} "
            f"FROM hub_daily_bars WHERE trade_date = :dt AND {code_col} IN ({placeholders})"
        )
        out: Dict[str, dict] = {}
        for row in self.session.execute(sql, params).fetchall():
            code = str(row[0]).strip()
            out[code] = {
                "open": float(row[1]) if row[1] is not None else None,
                "high": float(row[2]) if row[2] is not None else None,
                "low": float(row[3]) if row[3] is not None else None,
                "close": float(row[4]) if row[4] is not None else None,
                "pre_close": float(row[5]) if row[5] is not None else None,
            }
        return out
