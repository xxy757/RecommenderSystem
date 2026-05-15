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
from app.utils.trade_date import find_last_trading_day


class TrackService:
    """T+1 跟踪服务 — 负责 Step 7 的全部工作。"""

    def track(self, rec_date: Date) -> int:
        """
        跟踪指定推荐日期个股的 T+1 表现。

        流程:
            1. 查找 rec_date 的推荐记录
            2. 找到下一个有涨停数据的交易日作为 track_date
            3. 拉取 T+1 日线数据，计算收益指标
            4. 写入 track_results 表

        返回: 已保存的跟踪记录数。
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
            track_date = None
            for offset in range(1, 15):
                candidate = Date(rec_date.year, rec_date.month, rec_date.day)
                from datetime import timedelta
                candidate = candidate + timedelta(days=offset)
                if limit_up_repo.has_data(candidate):
                    track_date = candidate
                    break

            if track_date is None:
                logger.warning(f"No track_date found after {rec_date}")
                return 0

            logger.info(f"Tracking: rec_date={rec_date}, track_date={track_date}")

            # 3. 计算跟踪指标
            results = self._compute_tracking(recs, rec_date, track_date)

            # 4. 保存结果
            track_repo = TrackRepository(session)
            count = track_repo.save_tracking_results(results, rec_date, track_date)
            logger.info(f"Saved {count} tracking results for rec_date={rec_date}")

        return count

    def _compute_tracking(self, recs, rec_date: Date, track_date: Date) -> List[Dict]:
        """
        计算每条推荐的 T+1 跟踪指标。

        对每条推荐:
            - 拉取 track_date 的日线数据
            - 使用 pre_close（推荐日收盘价）作为参考价
            - max_return = (最高价 - 参考价) / 参考价 * 100
            - close_return = (收盘价 - 参考价) / 参考价 * 100
            - is_hit = 1 如果收盘涨幅 >= 9.8%（涨停），否则 0
        """
        results = []

        for rec in recs:
            track_date_str = track_date.strftime("%Y%m%d")
            df = fetch_stock_daily(rec.stock_code, track_date_str)

            if df.empty:
                results.append({
                    "rec_date": rec_date,
                    "track_date": track_date,
                    "stock_code": rec.stock_code,
                    "stock_name": rec.stock_name,
                    "open_price": None,
                    "high_price": None,
                    "close_price": None,
                    "max_return": None,
                    "close_return": None,
                    "is_hit": None,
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
                    is_hit = 1 if close_ret >= 9.8 else 0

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
        流水线中的跟踪步骤：自动找到 trade_date 前一个交易日的推荐并跟踪。
        """
        with session_scope() as session:
            yesterday = find_last_trading_day(session, trade_date)
        return self.track(yesterday)

    @staticmethod
    def _safe_float(row, candidates: List[str]):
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
