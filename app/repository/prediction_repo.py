"""
模型预测数据访问仓库。
提供模型预测结果的查询和写入操作。
"""

from datetime import date as Date
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models.orm import ModelPrediction
from app.models.database import upsert


class PredictionRepository:
    """
    模型预测数据仓库。

    函数作用:
        封装模型预测结果的数据库访问操作，包括预测记录的增删改查。

    入参:
        session: SQLAlchemy会话对象。

    返回值:
        无直接返回值，通过实例方法返回查询或操作结果。
    """

    def __init__(self, session: Session):
        """
        初始化预测仓库。

        函数作用:
            创建PredictionRepository实例，关联数据库会话。

        入参:
            session: SQLAlchemy会话对象，用于执行数据库操作。

        返回值:
            无。
        """
        self.session = session

    def save_predictions(self, records: List[dict], trade_date: Date, model_version: Optional[str] = None) -> int:
        """
        批量保存预测结果。

        函数作用:
            将模型预测结果批量写入数据库，使用upsert策略保证幂等性。

        入参:
            records: 预测结果字典列表，每个字典包含:
                - stock_code: 股票代码
                - stock_name: 股票名称
                - limit_up_prob: 涨停概率
            trade_date: 交易日期。
            model_version: 模型版本标识（可选）。

        返回值:
            int: 写入的记录数量。
        """
        count = 0
        for row in records:
            raw_score = row.get("raw_score")
            values = {
                "trade_date": trade_date,
                "stock_code": row["stock_code"],
                "stock_name": row["stock_name"],
                "limit_up_prob": float(row["limit_up_prob"]),
                "raw_score": float(raw_score) if raw_score is not None else None,
                "calibration_method": row.get("calibration_method"),
                "model_version": model_version,
            }
            upsert(self.session, ModelPrediction, values, ["trade_date", "stock_code"])
            count += 1
        return count

    def get_top_by_date(self, trade_date: Date, top_n: int = 20) -> List[ModelPrediction]:
        """
        获取指定日期概率最高的N条预测。

        函数作用:
            按涨停概率降序查询指定日期的预测结果，用于LLM推荐候选股筛选。

        入参:
            trade_date: 目标交易日期。
            top_n: 返回记录数量限制，默认为20。

        返回值:
            List[ModelPrediction]: 按概率降序的预测记录列表。
        """
        from sqlalchemy import desc
        return (
            self.session.query(ModelPrediction)
            .filter(ModelPrediction.trade_date == trade_date)
            .order_by(desc(ModelPrediction.limit_up_prob))
            .limit(top_n)
            .all()
        )

    def get_by_date_and_codes(self, trade_date: Date, codes: List[str]) -> dict:
        """
        获取指定日期、指定代码的预测概率。

        函数作用:
            批量查询特定股票的预测概率，返回股票代码到概率的映射字典。

        入参:
            trade_date: 目标交易日期。
            codes: 股票代码列表。

        返回值:
            dict: {stock_code: limit_up_prob} 格式的概率字典。
        """
        rows = (
            self.session.query(ModelPrediction)
            .filter(
                ModelPrediction.trade_date == trade_date,
                ModelPrediction.stock_code.in_(codes),
            )
            .all()
        )
        return {r.stock_code: r.limit_up_prob for r in rows}

    def get_count(self) -> int:
        """
        获取表中总记录数。

        函数作用:
            统计model_predictions表中的总记录数量。

        入参:
            无。

        返回值:
            int: 表中总记录数。
        """
        return self.session.query(ModelPrediction).count()
