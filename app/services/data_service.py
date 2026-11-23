"""
数据获取与入库服务。
负责从 AKShare 拉取数据、清洗、去重后写入数据库。
"""

from datetime import date as Date

import pandas as pd
from loguru import logger

from app.repository import session_scope
from app.repository.limit_up_repo import LimitUpRepository
from app.repository.sentiment_repo import SentimentRepository
from app.external.akshare_client import (
    fetch_limit_up_pool,
    fetch_market_breadth,
    fetch_previous_limit_up_performance,
)


class DataService:
    """
    数据获取与入库服务。

    函数作用:
        负责Step 1的完整工作：从AKShare拉取数据、清洗、去重后写入数据库。
        包括涨停板股票池、市场广度数据和前日涨停表现。

    入参:
        无。

    返回值:
        无直接返回值，通过实例方法返回操作结果。
    """

    def fetch_and_save(self, trade_date: Date) -> dict:
        """
        拉取并保存指定交易日的数据。

        函数作用:
            执行完整的数据获取与入库流程：
            1. 拉取涨停板股票池 → 写入daily_limit_up
            2. 拉取市场广度数据 → 写入daily_sentiment
            3. 拉取前日涨停今日表现（可选）

        入参:
            trade_date: 目标交易日期。

        返回值:
            dict: 包含limit_up_count（涨停记录数）和failed_tasks（失败任务列表）。
        """
        akshare_date = trade_date.strftime("%Y%m%d")
        failed_tasks = []

        with session_scope() as session:
            limit_up_repo = LimitUpRepository(session)
            sentiment_repo = SentimentRepository(session)

            # ---- 1. 拉取涨停板股票池 ----
            logger.info(f"Fetching limit-up pool for {trade_date}")
            df = fetch_limit_up_pool(akshare_date)

            limit_up_count = 0
            max_height = None
            blinked_count = None

            if not df.empty:
                count = limit_up_repo.save_from_dataframe(df, trade_date)
                logger.info(f"Saved {count} limit-up records for {trade_date}")
                limit_up_count = len(df)

                # 从涨停池中提取连板高度和炸板数
                rank_col = "连板数" if "连板数" in df.columns else None
                if rank_col:
                    heights = pd.to_numeric(df[rank_col], errors="coerce")
                    max_height = int(heights.max()) if not heights.isna().all() else None

                blinked_col = None
                for col in df.columns:
                    if "炸" in str(col):
                        blinked_col = col
                        break
                if blinked_col and df[blinked_col].dtype in ('int64', 'float64'):
                    blinked_count = int(df[blinked_col].sum())
            else:
                logger.warning(f"No limit-up data for {trade_date}")

            # ---- 2. 拉取市场广度（涨跌家数） ----
            # stock_zh_a_spot_em 只有实时快照：历史日期拿不到当日广度，
            # 硬拉会把“运行时刻”的涨跌家数写进历史日期，制造跨日污染。
            up_count = None
            down_count = None
            limit_down_count = None

            if trade_date == Date.today():
                try:
                    breadth_df = fetch_market_breadth(akshare_date)
                    if not breadth_df.empty:
                        for col, val in [("上涨家数", "up"), ("下跌家数", "down"), ("跌停家数", "limit_down")]:
                            if col in breadth_df.columns:
                                v = pd.to_numeric(breadth_df[col].iloc[0], errors="coerce")
                                if not pd.isna(v):
                                    if val == "up":
                                        up_count = int(v)
                                    elif val == "down":
                                        down_count = int(v)
                                    elif val == "limit_down":
                                        limit_down_count = int(v)
                except Exception as e:
                    logger.warning(f"Failed to fetch market breadth: {e}")
                    failed_tasks.append("market_breadth")
            else:
                logger.info(
                    f"Historical date {trade_date}: skipping realtime breadth snapshot"
                )

            # ---- 3. 保存市场情绪 ----
            sentiment_repo.upsert(
                trade_date=trade_date,
                up_count=up_count,
                down_count=down_count,
                limit_up_count=limit_up_count,
                limit_down_count=limit_down_count,
                blinked_count=blinked_count,
                max_board_height=max_height,
            )
            logger.info(f"Saved market sentiment for {trade_date}")

            # ---- 4. 拉取昨日涨停今日表现（可选，不影响主流程） ----
            try:
                prev_df = fetch_previous_limit_up_performance(akshare_date)
                if not prev_df.empty:
                    logger.info(f"Fetched {len(prev_df)} previous limit-up records for {akshare_date}")
            except Exception as e:
                logger.warning(f"Failed to fetch previous limit-up: {e}")

        return {
            "limit_up_count": limit_up_count,
            "failed_tasks": failed_tasks,
        }
