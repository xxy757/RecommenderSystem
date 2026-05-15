"""
跟踪结果数据访问仓库。
"""

from datetime import date as Date
from typing import List, Optional

from sqlalchemy.orm import Session
from sqlalchemy import func

from app.models.orm import TrackResult
from app.models.database import upsert


class TrackRepository:
    """跟踪结果数据仓库"""

    def __init__(self, session: Session):
        self.session = session

    def save_tracking_results(self, results: List[dict], rec_date: Date, track_date: Date) -> int:
        """批量保存跟踪结果（幂等 upsert）。返回写入记录数。"""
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
                "max_return": r.get("max_return"),
                "close_return": r.get("close_return"),
                "is_hit": r.get("is_hit"),
                "rec_rank": r.get("rec_rank"),
            }
            upsert(self.session, TrackResult, values, ["rec_date", "track_date", "stock_code"])
            count += 1
        return count

    def get_by_date_range(self, start_date: Date, end_date: Date) -> List[TrackResult]:
        """获取指定日期范围内的跟踪结果"""
        from sqlalchemy import desc
        return (
            self.session.query(TrackResult)
            .filter(
                TrackResult.rec_date >= start_date,
                TrackResult.rec_date <= end_date,
            )
            .order_by(desc(TrackResult.rec_date), TrackResult.rec_rank)
            .all()
        )

    def get_earliest_date(self) -> Optional[Date]:
        """获取最早的跟踪日期"""
        return self.session.query(func.min(TrackResult.rec_date)).scalar()

    def get_latest_date(self) -> Optional[Date]:
        """获取最新的跟踪日期"""
        return self.session.query(func.max(TrackResult.rec_date)).scalar()

    def get_count(self) -> int:
        return self.session.query(TrackResult).count()
