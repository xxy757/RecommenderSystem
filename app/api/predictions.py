"""
预测 API 端点。
提供模型预测排行查询。
"""

from datetime import date

from fastapi import APIRouter, Query

from app.repository import session_scope
from app.repository.prediction_repo import PredictionRepository
from app.schemas.responses import PredictionOut, PredictionList

router = APIRouter()


@router.get("/predictions/top", response_model=PredictionList)
def get_top_predictions(
    trade_date_str: str = Query(None, description="交易日期，格式 YYYY-MM-DD，默认为最新日期"),
    top_n: int = Query(20, description="返回前 N 名", ge=1, le=50),
):
    """
    获取模型预测概率最高的Top N候选股。

    函数作用:
        查询指定日期模型预测概率最高的候选股票列表。
        用于展示ML模型的选股结果，供LLM推荐参考。

    入参:
        trade_date_str: 交易日期（可选），格式YYYY-MM-DD，不传默认使用最新日期。
        top_n: 返回数量，默认为20，最大50。

    返回值:
        PredictionList: 包含交易日期、总数和预测列表的响应。
    """
    with session_scope() as session:
        repo = PredictionRepository(session)

        if trade_date_str is None:
            from sqlalchemy import func
            from app.models.orm import ModelPrediction
            latest = session.query(func.max(ModelPrediction.trade_date)).scalar()
            if latest is None:
                return PredictionList(trade_date=date.today(), total_count=0, top_predictions=[])
            trade_date = latest
        else:
            trade_date = date.fromisoformat(trade_date_str)

        rows = repo.get_top_by_date(trade_date, top_n)

        predictions = [
            PredictionOut(
                rank=i + 1,
                stock_code=r.stock_code,
                stock_name=r.stock_name,
                limit_up_prob=r.limit_up_prob,
                raw_score=r.raw_score,
                calibration_method=r.calibration_method,
            )
            for i, r in enumerate(rows)
        ]

        return PredictionList(
            trade_date=trade_date,
            total_count=len(predictions),
            top_predictions=predictions,
        )
