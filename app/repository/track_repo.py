"""
跟踪结果数据访问仓库。
提供跟踪结果的查询和写入操作。
"""

from datetime import date as Date
from typing import List, Optional

from sqlalchemy.orm import Session
from sqlalchemy import func

from app.models.orm import TrackResult
from app.models.database import upsert
from app.utils.market_calendar import is_session, next_session


class TrackRepository:
    """
    跟踪结果数据仓库。

    函数作用:
        封装跟踪结果的数据库访问操作，包括跟踪记录的增删改查。

    入参:
        session: SQLAlchemy会话对象。

    返回值:
        无直接返回值，通过实例方法返回查询或操作结果。
    """

    def __init__(self, session: Session):
        """
        初始化跟踪仓库。

        函数作用:
            创建TrackRepository实例，关联数据库会话。

        入参:
            session: SQLAlchemy会话对象，用于执行数据库操作。

        返回值:
            无。
        """
        self.session = session

    def save_tracking_results(self, results: List[dict], rec_date: Date, track_date: Date) -> int:
        """
        批量保存跟踪结果。

        函数作用:
            将T+1跟踪结果批量写入数据库，使用upsert策略保证幂等性。

        入参:
            results: 跟踪结果字典列表，每个字典包含:
                - rec_date: 推荐日期
                - track_date: 跟踪日期
                - stock_code: 股票代码
                - stock_name: 股票名称
                - open_price: 开盘价
                - high_price: 最高价
                - close_price: 收盘价
                - max_return: 最大收益率
                - close_return: 收盘收益率
                - is_hit: 是否命中涨停
                - rec_rank: 推荐排名
            rec_date: 推荐日期。
            track_date: 跟踪日期。

        返回值:
            int: 写入的记录数量。
        """
        # 保留旧日期/旧批次跟踪记录作为可追溯证据，不删除其他 track_date 行；
        # 同一 (rec_date, track_date, stock_code) 幂等 upsert。
        count = 0
        for r in results:
            values = {
                "rec_date": r["rec_date"],
                "track_date": r["track_date"],
                "stock_code": r["stock_code"],
                "stock_name": r["stock_name"],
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
                "rec_rank": r.get("rec_rank"),
            }
            upsert(self.session, TrackResult, values, ["rec_date", "track_date", "stock_code"])
            count += 1
        return count

    def get_by_date_range(self, start_date: Date, end_date: Date) -> List[TrackResult]:
        """
        获取指定日期范围内的跟踪结果。

        函数作用:
            查询指定日期范围内的所有跟踪记录，按推荐日期降序排列。

        入参:
            start_date: 开始日期。
            end_date: 结束日期。

        返回值:
            List[TrackResult]: 跟踪记录列表。
        """
        from sqlalchemy import desc
        rows = (
            self.session.query(TrackResult)
            .filter(
                TrackResult.rec_date >= start_date,
                TrackResult.rec_date <= end_date,
            )
            .order_by(desc(TrackResult.rec_date), TrackResult.rec_rank)
            .all()
        )
        # 底表保留旧错日证据，但统计/查询仅接受交易日历的精确下一交易日；
        # 无正确日或错日行 id 更晚时都不会被重新计入。
        valid = []
        for row in rows:
            if not is_session(row.rec_date):
                continue
            if next_session(row.rec_date) != row.track_date:
                continue
            valid.append(row)
        return valid

    def get_earliest_date(self) -> Optional[Date]:
        """
        获取最早的跟踪日期。

        函数作用:
            查询track_results表中最早一次跟踪的日期。

        入参:
            无。

        返回值:
            Date或None: 最早的跟踪日期，如无记录则返回None。
        """
        return self.session.query(func.min(TrackResult.rec_date)).scalar()

    def get_latest_date(self) -> Optional[Date]:
        """
        获取最新的跟踪日期。

        函数作用:
            查询track_results表中最近一次跟踪的日期。

        入参:
            无。

        返回值:
            Date或None: 最新的跟踪日期，如无记录则返回None。
        """
        return self.session.query(func.max(TrackResult.rec_date)).scalar()

    def get_count(self) -> int:
        """
        获取表中总记录数。

        函数作用:
            统计track_results表中的总记录数量。

        入参:
            无。

        返回值:
            int: 表中总记录数。
        """
        return self.session.query(TrackResult).count()
