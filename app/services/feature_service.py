"""
特征工程服务。
负责从涨停板数据计算个股特征，并写入 stock_features 表。
严格遵循无未来信息泄露原则：所有计算仅使用 <= trade_date 的数据。
"""

from datetime import date as Date
from typing import List

import pandas as pd
from loguru import logger

from app.repository import session_scope
from app.repository.limit_up_repo import LimitUpRepository
from app.repository.sentiment_repo import SentimentRepository
from app.repository.feature_repo import FeatureRepository
from app.ml.features import (
    compute_board_time_minutes,
    compute_is_first_board,
    compute_seal_strength,
)


class FeatureService:
    """
    特征工程服务。

    函数作用:
        负责Step 2的完整工作：从涨停板数据计算个股特征，并写入stock_features表。
        严格遵循无未来信息泄露原则：所有计算仅使用 <= trade_date 的数据。

    入参:
        无。

    返回值:
        无直接返回值，通过实例方法返回操作结果。
    """

    def compute_and_save(self, trade_date: Date) -> int:
        """
        为指定交易日计算所有涨停个股的特征并写入数据库。

        函数作用:
            从涨停板数据提取特征，包括封板时间、封单强度、换手率、跳空幅度等，
            并关联前一日市场情绪数据。

        入参:
            trade_date: 目标交易日期。

        返回值:
            int: 计算并保存的特征记录数量。
        """
        with session_scope() as session:
            limit_up_repo = LimitUpRepository(session)
            sentiment_repo = SentimentRepository(session)
            feature_repo = FeatureRepository(session)

            # 获取涨停板股票池
            rows = limit_up_repo.get_by_date(trade_date)
            if not rows:
                logger.info(f"No limit-up records for {trade_date}, skipping feature computation")
                return 0

            # 获取前一交易日的市场情绪（无未来泄露：trade_date < current）
            prev_sentiment = sentiment_repo.get_previous(trade_date)

            # 统计当日各板块涨停家数（板块强度 sector_strength：无未来信息泄露，仅用当日涨停池聚合）
            sector_counts = {}
            for r in rows:
                sec = (r.sector or "").strip()
                if sec:
                    sector_counts[sec] = sector_counts.get(sec, 0) + 1

            records = []
            for r in rows:
                bt_min = compute_board_time_minutes(r.limit_up_time)
                seal_str = compute_seal_strength(r.seal_amount, r.float_market_cap)

                # 开盘涨幅 = (开盘价 - 前收盘) / 前收盘 * 100
                gap_pct = None
                if r.open_price and r.pre_close and r.pre_close > 0:
                    gap_pct = round((r.open_price - r.pre_close) / r.pre_close * 100, 2)

                # 日内振幅 = (最高价 - 最低价) / 前收盘 * 100
                day_range_pct = None
                if r.high_price and r.low_price and r.pre_close and r.pre_close > 0:
                    day_range_pct = round((r.high_price - r.low_price) / r.pre_close * 100, 2)

                sec = (r.sector or "").strip()
                sec_strength = float(sector_counts[sec]) if sec in sector_counts else None

                records.append({
                    "trade_date": trade_date,
                    "stock_code": r.stock_code,
                    "stock_name": r.stock_name,
                    "board_time_minutes": bt_min,
                    "seal_strength": seal_str,
                    "is_first_board": compute_is_first_board(r.limit_up_rank),
                    "board_height": r.limit_up_rank,
                    "turnover_rate": r.turn_over,
                    "volume_ratio": None,
                    "sector_strength": sec_strength,
                    "gap_pct": gap_pct,
                    "day_range_pct": day_range_pct,
                    "prev_limit_up_count": prev_sentiment.limit_up_count if prev_sentiment else None,
                    "prev_blink_rate": prev_sentiment.blink_rate if prev_sentiment else None,
                    "prev_market_sent_idx": prev_sentiment.market_sent_idx if prev_sentiment else None,
                    "label": None,
                })

            count = feature_repo.save_from_dicts(records)
            logger.info(f"Computed and saved features for {count} stocks on {trade_date}")
            return count
