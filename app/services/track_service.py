"""
T+1 收益跟踪服务。
计算推荐个股在 T+1 日的实际表现（最大收益、收盘收益、涨停命中）。
"""

from datetime import date as Date
from typing import List, Dict

from loguru import logger

from app.repository import session_scope
from app.repository.track_repo import TrackRepository
from app.repository.recommendation_repo import RecommendationRepository
from app.repository.limit_up_repo import LimitUpRepository
from app.external.akshare_client import fetch_stock_daily
from app.utils.trade_date import find_last_trading_day, get_next_trading_day


def get_limit_up_threshold(stock_code: str, stock_name: str = "") -> float:
    """
    根据股票代码和名称返回对应的涨停判定阈值（百分比）。

    规则：
    - ST / *ST 股：4.8%（对应 5% 涨停限制）
    - 科创板（688/689 开头）、创业板（300/301 开头）：19.6%（对应 20% 涨停限制）
    - 北交所（8/4/92 开头）：29.4%（对应 30% 涨停限制）
    - 主板及其他：9.8%（对应 10% 涨停限制）
    """
    name_upper = (stock_name or "").strip().upper()
    if name_upper.startswith(("ST", "*ST", "SST", "S*ST")):
        return 4.8

    code = (stock_code or "").strip()
    if code.startswith(("300", "301", "688", "689")):
        return 19.6
    if code.startswith(("8", "4", "92")):
        return 29.4
    return 9.8


class TrackService:
    """
    T+1跟踪服务。

    函数作用:
        负责Step 7的完整工作：计算推荐个股在T+1日的实际表现
        （最大收益、收盘收益、涨停命中）。

    入参:
        无。

    返回值:
        无直接返回值，通过实例方法返回操作结果。
    """

    def track(self, rec_date: Date) -> int:
        """
        跟踪指定推荐日期个股的T+1表现。

        函数作用:
            1. 查找rec_date的推荐记录
            2. 找到下一个有涨停数据的交易日作为track_date
            3. 拉取T+1日线数据，计算收益指标
            4. 写入track_results表

        入参:
            rec_date: 推荐日期。

        返回值:
            int: 已保存的跟踪记录数量。
        """
        with session_scope() as session:
            rec_repo = RecommendationRepository(session)
            limit_up_repo = LimitUpRepository(session)

            # 1. 获取推荐记录
            recs = rec_repo.get_by_date(rec_date)
            if not recs:
                logger.info(f"No recommendations for {rec_date}")
                return 0

            # 2. 找 T+1 跟踪日（下一个有数据的交易日）
            track_date = get_next_trading_day(session, rec_date)
            if track_date is None:
                logger.warning(f"No track_date found after {rec_date}")
                return 0

            logger.info(f"Tracking: rec_date={rec_date}, track_date={track_date}")

            # 获取 T+1 日本地涨停池（当日线接口不可用时兜底判定 is_hit 及收盘价）
            limit_up_rows = {
                row.stock_code: row
                for row in limit_up_repo.get_by_date(track_date)
            }

            # 3. 计算跟踪指标
            results = self._compute_tracking(
                recs, rec_date, track_date, limit_up_rows=limit_up_rows
            )

            # 4. 保存结果
            track_repo = TrackRepository(session)
            count = track_repo.save_tracking_results(results, rec_date, track_date)
            logger.info(f"Saved {count} tracking results for rec_date={rec_date}")

        return count

    def _compute_tracking(
        self,
        recs,
        rec_date: Date,
        track_date: Date,
        limit_up_rows: dict = None,
    ) -> List[Dict]:
        """
        计算每条推荐的T+1跟踪指标。

        函数作用:
            对每条推荐：
            - 拉取track_date的日线数据
            - 使用pre_close（推荐日收盘价）作为参考价
            - max_return = (最高价 - 参考价) / 参考价 * 100
            - close_return = (收盘价 - 参考价) / 参考价 * 100
            - is_hit = 1 如果收盘涨幅 >= 对应板块涨停阈值（或存在于当日涨停池），否则 0
            - 若外部日线接口返回空，但传入了本地涨停池 limit_up_rows，则使用本地涨停池兜底判定 is_hit
        """
        results = []

        for rec in recs:
            track_date_str = track_date.strftime("%Y%m%d")
            df = fetch_stock_daily(rec.stock_code, track_date_str)
            threshold = get_limit_up_threshold(rec.stock_code, rec.stock_name)

            if df.empty:
                # 若传入了本地涨停池字典，可用本地涨停池精确判定是否命中涨停
                lu_row = limit_up_rows.get(rec.stock_code) if limit_up_rows is not None else None
                fallback_hit = (1 if lu_row is not None else 0) if limit_up_rows is not None else None
                fallback_ret = (
                    round(10.0 if threshold == 9.8 else (20.0 if threshold == 19.6 else (5.0 if threshold == 4.8 else 30.0)), 2)
                    if lu_row is not None else None
                )
                results.append({
                    "rec_date": rec_date,
                    "track_date": track_date,
                    "stock_code": rec.stock_code,
                    "stock_name": rec.stock_name,
                    "open_price": lu_row.open_price if lu_row else None,
                    "high_price": lu_row.high_price if lu_row else None,
                    "close_price": lu_row.close_price if lu_row else None,
                    "max_return": fallback_ret,
                    "close_return": fallback_ret,
                    "is_hit": fallback_hit,
                    "rec_rank": rec.rank,
                })
                continue

            row = df.iloc[0]
            open_p = self._safe_float(row, ["open"])
            high_p = self._safe_float(row, ["high"])
            close_p = self._safe_float(row, ["close"])
            pre_close = self._safe_float(row, ["pre_close"])

            max_ret = None
            close_ret = None
            is_hit = None

            if pre_close and pre_close > 0:
                if high_p is not None:
                    max_ret = round((high_p - pre_close) / pre_close * 100, 2)
                if close_p is not None:
                    close_ret = round((close_p - pre_close) / pre_close * 100, 2)
                    is_hit = 1 if close_ret >= threshold else 0
            elif limit_up_rows is not None:
                is_hit = 1 if rec.stock_code in limit_up_rows else 0

            results.append({
                "rec_date": rec_date,
                "track_date": track_date,
                "stock_code": rec.stock_code,
                "stock_name": rec.stock_name,
                "open_price": open_p,
                "high_price": high_p,
                "close_price": close_p,
                "max_return": max_ret,
                "close_return": close_ret,
                "is_hit": is_hit,
                "rec_rank": rec.rank,
            })

        hits = sum(1 for r in results if r.get("is_hit") == 1)
        logger.info(
            f"Computed tracking: {rec_date} -> {track_date}, "
            f"{len(results)} stocks, hits={hits}"
        )
        return results

    def track_yesterday(self, trade_date: Date) -> int:
        """
        流水线中的跟踪步骤。

        函数作用:
            自动找到trade_date前一个交易日的推荐并跟踪。

        入参:
            trade_date: 目标交易日期。

        返回值:
            int: 已保存的跟踪记录数量。
        """
        with session_scope() as session:
            yesterday = find_last_trading_day(session, trade_date)
        return self.track(yesterday)

    @staticmethod
    def _safe_float(row, candidates: List[str]):
        """
        安全地从DataFrame行中获取浮点数值。

        函数作用:
            按优先级尝试从多个候选列名中获取浮点数值。

        入参:
            row: DataFrame行数据。
            candidates: 候选列名列表。

        返回值:
            float或None: 找到的浮点数值或None。
        """
        for col in candidates:
            if col in row.index and not (hasattr(row[col], '__len__') and len(row[col]) == 0):
                try:
                    import pandas as pd
                    val = row[col]
                    if pd.isna(val):
                        continue
                    return float(val)
                except (ValueError, TypeError):
                    continue
        return None
