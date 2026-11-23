"""
市场情绪数据访问仓库。
提供市场情绪指标的查询和写入操作。
"""

from datetime import date as Date, datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.models.orm import DailySentiment


class SentimentRepository:
    """
    市场情绪数据仓库。

    函数作用:
        封装市场情绪数据的数据库访问操作，包括情绪指标的增删改查。

    入参:
        session: SQLAlchemy会话对象。

    返回值:
        无直接返回值，通过实例方法返回查询或操作结果。
    """

    def __init__(self, session: Session):
        """
        初始化市场情绪仓库。

        函数作用:
            创建SentimentRepository实例，关联数据库会话。

        入参:
            session: SQLAlchemy会话对象，用于执行数据库操作。

        返回值:
            无。
        """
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

        函数作用:
            将每日市场情绪指标写入数据库，如已存在则更新字段，否则插入新记录。
            自动计算炸板率（blinked_count / (blinked_count + limit_up_count)）。

        入参:
            trade_date: 交易日期。
            up_count: 上涨家数。
            down_count: 下跌家数。
            limit_up_count: 涨停家数。
            limit_down_count: 跌停家数。
            blinked_count: 炸板数量。
            max_board_height: 最高连板高度。

        返回值:
            无。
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
        """
        获取指定日期的市场情绪数据。

        函数作用:
            查询指定交易日期的市场情绪记录。

        入参:
            trade_date: 目标交易日期。

        返回值:
            DailySentiment或None: 该日期的情绪记录，如不存在则返回None。
        """
        return (
            self.session.query(DailySentiment)
            .filter(DailySentiment.trade_date == trade_date)
            .first()
        )

    def get_previous(
        self,
        trade_date: Date,
        max_age_days: int = 14,
    ) -> Optional[DailySentiment]:
        """
        获取trade_date之前最近一个交易日的市场情绪。

        函数作用:
            查询指定日期之前最近的市场情绪数据，用于特征计算。
            如果最近一条记录距 trade_date 超过 max_age_days，视为数据缺失
            返回 None：特征宁可为空，也不能拿一个月前的情绪冒充上一交易日。

        入参:
            trade_date: 参考交易日期。
            max_age_days: 允许的最大回溯天数，默认14天（覆盖春节/国庆长假）。

        返回值:
            DailySentiment或None: 最近的非当日情绪记录，过期或不存在时返回None。
        """
        row = (
            self.session.query(DailySentiment)
            .filter(DailySentiment.trade_date < trade_date)
            .order_by(DailySentiment.trade_date.desc())
            .first()
        )
        if row is None:
            return None
        if (trade_date - row.trade_date).days > max_age_days:
            return None
        return row

    def get_count(self) -> int:
        """
        获取表中总记录数。

        函数作用:
            统计daily_sentiment表中的总记录数量。

        入参:
            无。

        返回值:
            int: 表中总记录数。
        """
        return self.session.query(DailySentiment).count()
