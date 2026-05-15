"""
市场情绪数据访问仓库。
"""

from datetime import date as Date, datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.models.orm import DailySentiment


class SentimentRepository:
    """市场情绪数据仓库"""

    def __init__(self, session: Session):
        self.session = session

    def upsert(
        self,
        trade_date: Date,
        up_count: Optional[int] = None,
        down_count: Optional[int] = None,
        limit_up_count: Optional[int] = None,
        limit_down_count: Optional[int] = None,
        blinked_count: Optional[int] = None,
        max_board_height: Optional[int] = None,
    ) -> None:
        """
        保存或更新每日市场情绪指标。
        如果数据已存在则更新字段，否则插入新记录。
        """
        blink_rate = None
        if blinked_count is not None and limit_up_count is not None and limit_up_count > 0:
            blink_rate = round(blinked_count / (blinked_count + limit_up_count), 4)

        fields_to_update = {
            "up_count": up_count,
            "down_count": down_count,
            "limit_up_count": limit_up_count,
            "limit_down_count": limit_down_count,
            "blinked_count": blinked_count,
            "max_board_height": max_board_height,
            "blink_rate": blink_rate,
        }

        existing = self.session.query(DailySentiment).filter_by(trade_date=trade_date).first()
        if existing:
            for field, value in fields_to_update.items():
                if value is not None:
                    setattr(existing, field, value)
            existing.updated_at = datetime.now()
        else:
            obj = DailySentiment(
                trade_date=trade_date,
                **{k: v for k, v in fields_to_update.items()},
            )
            self.session.add(obj)

    def get_by_date(self, trade_date: Date) -> Optional[DailySentiment]:
        """获取指定日期的市场情绪数据"""
        return (
            self.session.query(DailySentiment)
            .filter(DailySentiment.trade_date == trade_date)
            .first()
        )

    def get_previous(self, trade_date: Date) -> Optional[DailySentiment]:
        """获取 trade_date 之前最近一个交易日的市场情绪"""
        return (
            self.session.query(DailySentiment)
            .filter(DailySentiment.trade_date < trade_date)
            .order_by(DailySentiment.trade_date.desc())
            .first()
        )

    def get_count(self) -> int:
        """获取表中总记录数"""
        return self.session.query(DailySentiment).count()
