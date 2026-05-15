"""
模型预测数据访问仓库。
"""

from datetime import date as Date
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models.orm import ModelPrediction
from app.models.database import upsert


class PredictionRepository:
    """模型预测数据仓库"""

    def __init__(self, session: Session):
        self.session = session

    def save_predictions(self, records: List[dict], trade_date: Date, model_version: Optional[str] = None) -> int:
        """批量保存预测结果（幂等 upsert）。返回写入记录数。"""
        count = 0
        for row in records:
            values = {
                "trade_date": trade_date,
                "stock_code": row["stock_code"],
                "stock_name": row["stock_name"],
                "limit_up_prob": float(row["limit_up_prob"]),
                "model_version": model_version,
            }
            upsert(self.session, ModelPrediction, values, ["trade_date", "stock_code"])
            count += 1
        return count

    def get_top_by_date(self, trade_date: Date, top_n: int = 20) -> List[ModelPrediction]:
        """获取指定日期概率最高的 N 条预测"""
        from sqlalchemy import desc
        return (
            self.session.query(ModelPrediction)
            .filter(ModelPrediction.trade_date == trade_date)
            .order_by(desc(ModelPrediction.limit_up_prob))
            .limit(top_n)
            .all()
        )

    def get_by_date_and_codes(self, trade_date: Date, codes: List[str]) -> dict:
        """获取指定日期、指定代码的预测概率，返回 {code: prob} 字典"""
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
        return self.session.query(ModelPrediction).count()
