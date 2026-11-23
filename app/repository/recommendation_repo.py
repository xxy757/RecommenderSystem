"""
LLM 推荐数据访问仓库。
提供LLM推荐结果的查询和写入操作。
"""

from datetime import date as Date
from typing import List, Optional

from sqlalchemy.orm import Session
from sqlalchemy import func

from app.models.orm import Recommendation
from app.models.database import upsert


class RecommendationRepository:
    """
    LLM 推荐数据仓库。

    函数作用:
        封装LLM推荐结果的数据库访问操作，包括推荐记录的增删改查。

    入参:
        session: SQLAlchemy会话对象。

    返回值:
        无直接返回值，通过实例方法返回查询或操作结果。
    """

    def __init__(self, session: Session):
        """
        初始化推荐仓库。

        函数作用:
            创建RecommendationRepository实例，关联数据库会话。

        入参:
            session: SQLAlchemy会话对象，用于执行数据库操作。

        返回值:
            无。
        """
        self.session = session

    def save_recommendations(self, items: List[dict], trade_date: Date) -> int:
        """
        批量保存推荐结果。

        函数作用:
            先删除该交易日已有的推荐，再写入本次结果。重跑同一天时推荐
            列表必须整体替换——否则新旧两批混在一起会出现重复排名和已
            淘汰的股票。

        入参:
            items: 推荐结果字典列表，每个字典包含:
                - stock_code: 股票代码
                - stock_name: 股票名称
                - reason: 推荐理由
                - risk: 风险提示
                - model_prob: 模型概率
                - rank: 排名
            trade_date: 交易日期。

        返回值:
            int: 写入的记录数量。
        """
        self.session.query(Recommendation).filter_by(trade_date=trade_date).delete()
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
        """
        获取指定日期的推荐。

        函数作用:
            查询指定交易日期的LLM推荐结果，按排名升序排列。

        入参:
            trade_date: 目标交易日期。

        返回值:
            List[Recommendation]: 按排名升序的推荐记录列表。
        """
        return (
            self.session.query(Recommendation)
            .filter(Recommendation.trade_date == trade_date)
            .order_by(Recommendation.rank)
            .all()
        )

    def get_latest_date(self) -> Optional[Date]:
        """
        获取最新的推荐日期。

        函数作用:
            查询recommendations表中最近一次推荐的日期。

        入参:
            无。

        返回值:
            Date或None: 最新的推荐日期，如无记录则返回None。
        """
        return (
            self.session.query(func.max(Recommendation.trade_date))
            .scalar()
        )

    def get_all_dates(self) -> List[Date]:
        return (
            self.session.query(Recommendation.trade_date)
            .distinct()
            .order_by(Recommendation.trade_date.desc())
            .all()
        )

    def get_count(self) -> int:
        """
        获取表中总记录数。

        函数作用:
            统计recommendations表中的总记录数量。

        入参:
            无。

        返回值:
            int: 表中总记录数。
        """
        return self.session.query(Recommendation).count()

    def get_recent(self, limit: int = 50) -> List[Recommendation]:
        """
        获取最近N条推荐。

        函数作用:
            按日期降序获取最近的推荐记录。

        入参:
            limit: 返回记录数量限制，默认为50。

        返回值:
            List[Recommendation]: 按日期降序的推荐记录列表。
        """
        from sqlalchemy import desc
        return (
            self.session.query(Recommendation)
            .order_by(desc(Recommendation.trade_date), Recommendation.rank)
            .limit(limit)
            .all()
        )
