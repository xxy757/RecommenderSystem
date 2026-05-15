"""
LLM 推荐数据访问仓库。
"""

from datetime import date as Date
from typing import List, Optional

from sqlalchemy.orm import Session
from sqlalchemy import func

from app.models.orm import Recommendation
from app.models.database import upsert


class RecommendationRepository:
    """LLM 推荐数据仓库"""

    def __init__(self, session: Session):
        self.session = session

    def save_recommendations(self, items: List[dict], trade_date: Date) -> int:
        """批量保存推荐结果（幂等 upsert）。返回写入记录数。"""
        count = 0
        for item in items:
            values = {
                "trade_date": trade_date,
                "stock_code": item["stock_code"],
                "stock_name": item["stock_name"],
                "reason": item.get("reason"),
                "risk": item.get("risk"),
                "model_prob": item.get("model_prob"),
                "rank": item.get("rank"),
            }
            upsert(self.session, Recommendation, values, ["trade_date", "stock_code"])
            count += 1
        return count

    def get_by_date(self, trade_date: Date) -> List[Recommendation]:
        """获取指定日期的推荐，按排名升序"""
        return (
            self.session.query(Recommendation)
            .filter(Recommendation.trade_date == trade_date)
            .order_by(Recommendation.rank)
            .all()
        )

    def get_latest_date(self) -> Optional[Date]:
        """获取最新的推荐日期"""
        return (
            self.session.query(func.max(Recommendation.trade_date))
            .scalar()
        )

    def get_count(self) -> int:
        return self.session.query(Recommendation).count()

    def get_recent(self, limit: int = 50) -> List[Recommendation]:
        """获取最近 N 条推荐"""
        from sqlalchemy import desc
        return (
            self.session.query(Recommendation)
            .order_by(desc(Recommendation.trade_date), Recommendation.rank)
            .limit(limit)
            .all()
        )
