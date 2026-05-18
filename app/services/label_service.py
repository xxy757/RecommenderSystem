"""
标签构建服务。
负责在 T+1 数据可用后为历史特征打标签。
Label = 1 表示该股票在 T+1 日涨停，否则为 0。
"""

from datetime import date as Date, timedelta
from typing import Optional

from loguru import logger

from app.repository import session_scope
from app.repository.limit_up_repo import LimitUpRepository
from app.repository.feature_repo import FeatureRepository
from app.utils.trade_date import get_next_trading_day
from app.config import TRAIN_WINDOW_DAYS


class LabelService:
    """
    标签构建服务。

    函数作用:
        负责Step 3的完整工作：在T+1数据可用后为历史特征打标签。
        Label = 1表示该股票在T+1日涨停，否则为0。

    入参:
        无。

    返回值:
        无直接返回值，通过实例方法返回操作结果。
    """

    def compute_for_date(self, trade_date: Date) -> int:
        """
        为trade_date的所有特征记录打标签。

        函数作用:
            检查T+1日是否涨停，为指定日期的特征记录标注标签。
            仅对T+1数据可用的特征进行标注。

        入参:
            trade_date: 目标交易日期。

        返回值:
            int: 已标注的特征记录数量。
        """
        with session_scope() as session:
            limit_up_repo = LimitUpRepository(session)
            feature_repo = FeatureRepository(session)

            next_date = get_next_trading_day(session, trade_date)
            if next_date is None:
                logger.info(f"No next trading day found for {trade_date}, skipping labels")
                return 0

            # 获取 T+1 日所有涨停股票代码
            limit_up_next = limit_up_repo.get_limit_up_codes(next_date)

            # 获取 trade_date 日所有尚未打标签的特征
            features = feature_repo.get_by_date(trade_date)
            unlabeled = [f for f in features if f.label is None]

            if not unlabeled:
                logger.info(f"No unlabeled features for {trade_date}, next_date={next_date}")
                return 0

            count = 0
            for f in unlabeled:
                f.label = 1 if f.stock_code in limit_up_next else 0
                count += 1

            logger.info(
                f"Labeled {count} features for {trade_date} "
                f"(next_date={next_date}, limit_up_on_next={len(limit_up_next)})"
            )
            return count

    def compute_batch(self, start_date: Date, end_date: Date) -> int:
        """
        为一段日期范围内的特征批量打标签。

        函数作用:
            遍历指定日期范围，为每一天的特征记录打标签。
            适用于历史数据回填标签。

        入参:
            start_date: 开始日期。
            end_date: 结束日期。

        返回值:
            int: 已标注的特征记录总数。
        """
        total = 0
        current = start_date
        while current <= end_date:
            try:
                n = self.compute_for_date(current)
                total += n
            except Exception as e:
                logger.error(f"Skipping {current} due to error: {e}")
            current += timedelta(days=1)
        logger.info(f"Batch labeled {total} features from {start_date} to {end_date}")
        return total

    def build_labels_for_pipeline(self, trade_date: Date) -> int:
        """
        流水线中的标签构建步骤。

        函数作用:
            自动判断需要回填的日期范围：
            - 如果存在较早的未标注数据，回填范围扩展到训练窗口天数（默认180天）
            - 否则仅回填最近10天

        入参:
            trade_date: 目标交易日期。

        返回值:
            int: 已标注的特征记录总数。
        """
        with session_scope() as session:
            feature_repo = FeatureRepository(session)

            has_unlabeled = feature_repo.has_unlabeled(trade_date - timedelta(days=10))

        if has_unlabeled:
            backfill_days = TRAIN_WINDOW_DAYS
            logger.info(
                f"Unlabeled features found before {trade_date - timedelta(days=10)}, "
                f"extending backfill to {backfill_days} days"
            )
        else:
            backfill_days = 10

        label_start = trade_date - timedelta(days=backfill_days)
        label_end = trade_date - timedelta(days=1)
        return self.compute_batch(label_start, label_end)
