"""
个股特征数据访问仓库。
"""

from datetime import date as Date
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models.orm import StockFeatures
from app.models.database import upsert


class FeatureRepository:
    """个股特征数据仓库"""

    def __init__(self, session: Session):
        self.session = session

    def save_from_dicts(self, records: List[dict]) -> int:
        """从字典列表批量 upsert 特征数据。返回写入记录数。"""
        count = 0
        for row in records:
            values = {
                "trade_date": row["trade_date"],
                "stock_code": row["stock_code"],
                "stock_name": row["stock_name"],
                "board_time_minutes": row.get("board_time_minutes"),
                "seal_strength": row.get("seal_strength"),
                "is_first_board": row.get("is_first_board"),
                "board_height": row.get("board_height"),
                "turnover_rate": row.get("turnover_rate"),
                "volume_ratio": row.get("volume_ratio"),
                "sector_strength": row.get("sector_strength"),
                "gap_pct": row.get("gap_pct"),
                "day_range_pct": row.get("day_range_pct"),
                "prev_limit_up_count": row.get("prev_limit_up_count"),
                "prev_blink_rate": row.get("prev_blink_rate"),
                "prev_market_sent_idx": row.get("prev_market_sent_idx"),
                "label": row.get("label"),
            }
            upsert(self.session, StockFeatures, values, ["trade_date", "stock_code"])
            count += 1
        return count

    def get_by_date(self, trade_date: Date) -> List[StockFeatures]:
        """获取指定日期的全部特征"""
        return (
            self.session.query(StockFeatures)
            .filter(StockFeatures.trade_date == trade_date)
            .all()
        )

    def get_unlabeled(self, before_date: Date) -> List[StockFeatures]:
        """获取 before_date 之前未打标签的特征"""
        return (
            self.session.query(StockFeatures)
            .filter(
                StockFeatures.trade_date < before_date,
                StockFeatures.label.is_(None),
            )
            .all()
        )

    def has_unlabeled(self, before_date: Date) -> bool:
        """检查 before_date 之前是否存在未打标签的特征"""
        return (
            self.session.query(StockFeatures)
            .filter(
                StockFeatures.trade_date < before_date,
                StockFeatures.label.is_(None),
            )
            .first() is not None
        )

    def update_labels(self, trade_date: Date, labels: dict) -> int:
        """
        批量更新指定日期的标签。
        labels: {stock_code: 0/1} 字典。
        返回更新的记录数。
        """
        features = self.get_by_date(trade_date)
        count = 0
        for f in features:
            if f.label is None and f.stock_code in labels:
                f.label = labels[f.stock_code]
                count += 1
        return count

    def get_count(self) -> int:
        return self.session.query(StockFeatures).count()
