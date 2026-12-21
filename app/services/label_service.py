"""
标签构建服务。
负责在 T+1 数据可用后为历史特征打标签。
Label = 1 表示该股票在 T+1 日涨停，否则为 0。
"""

from datetime import date as Date, date, timedelta
from typing import Optional

from loguru import logger

from app.repository import session_scope
from app.repository.limit_up_repo import LimitUpRepository
from app.repository.feature_repo import FeatureRepository
from app.utils.market_calendar import is_session, next_session, timestamp_session_date
from app.config import TRAIN_WINDOW_DAYS


def _observation_available(observation, as_of: Optional[Date]) -> bool:
    """目标观测是否在 as_of 盘后时点已可见（available_at 按上海自然日比较）。"""
    if as_of is None:
        return True
    if observation.trade_date > as_of:
        return False
    if observation.available_at:
        available_day = timestamp_session_date(observation.available_at)
        if available_day is None or available_day > as_of:
            return False
    return True


class LabelService:
    """
    标签构建服务。

    函数作用:
        负责Step 3的完整工作：在T+1数据可用后为历史特征打标签。
        Label = 1表示该股票在T+1日涨停，否则为0。只填空值，不覆盖已有标签。
    """

    def compute_for_date(self, trade_date: Date, as_of: Optional[Date] = None) -> int:
        """
        为trade_date的所有未标注特征记录打标签。

        使用交易日历定位精确下一交易日；没有下一交易日（日历范围外或
        覆盖末端）、目标日观测缺失/不完整/失败，或目标观测在 as_of 之后
        才可见时保留未知，不跨日、不猜负例。
        """
        if not is_session(trade_date):
            logger.info(f"{trade_date} is not a covered trading session, skipping labels")
            return 0

        next_date = next_session(trade_date)
        if next_date is None:
            logger.info(f"No next trading day found for {trade_date}, skipping labels")
            return 0

        with session_scope() as session:
            limit_up_repo = LimitUpRepository(session)
            feature_repo = FeatureRepository(session)

            observation = limit_up_repo.get_limit_up_observation(next_date)
            if not observation.complete:
                logger.info(
                    f"Target observation unavailable for {next_date} "
                    f"({observation.source}:{observation.reason}); skipping {trade_date}"
                )
                return 0
            if not _observation_available(observation, as_of):
                logger.info(
                    f"Target observation for {next_date} is not visible as of {as_of}; "
                    f"skipping {trade_date}"
                )
                return 0

            limit_up_codes = observation.codes or frozenset()

            features = feature_repo.get_by_date(trade_date)
            unlabeled = [f for f in features if f.label is None]

            if not unlabeled:
                logger.info(f"No unlabeled features for {trade_date}, next_date={next_date}")
                return 0

            count = 0
            for f in unlabeled:
                f.label = 1 if f.stock_code in limit_up_codes else 0
                count += 1

            logger.info(
                f"Labeled {count} features for {trade_date} "
                f"(next_date={next_date}, source={observation.source}, "
                f"limit_up_on_next={len(limit_up_codes)})"
            )
            return count

    def compute_batch(
        self,
        start_date: Date,
        end_date: Date,
        as_of: Optional[Date] = None,
    ) -> int:
        """
        为一段日期范围内的特征批量打标签（跳过已标注，幂等可重跑）。
        """
        total = 0
        current = start_date
        while current <= end_date:
            try:
                n = self.compute_for_date(current, as_of=as_of)
                total += n
            except Exception as e:
                logger.error(f"Skipping {current} due to error: {e}")
            current += timedelta(days=1)
        logger.info(f"Batch labeled {total} features from {start_date} to {end_date}")
        return total

    def build_labels_for_pipeline(self, trade_date: Date) -> int:
        """
        流水线中的标签构建步骤。

        自动判断需要回填的日期范围；补跑历史日期时以 trade_date 盘后为
        可见截止，不读取更晚的目标交易日观测。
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
        label_end = trade_date
        return self.compute_batch(label_start, label_end, as_of=trade_date)
