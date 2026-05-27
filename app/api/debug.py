from fastapi import APIRouter
from app.repository import session_scope
from app.models.orm import ModelPrediction, Recommendation, TrackResult
from sqlalchemy import func

router = APIRouter()

@router.get("/debug/db")
def debug_db():
    """
    数据库调试信息查询。

    函数作用:
        查询数据库中的记录统计信息，包括推荐、预测和跟踪的记录数和日期分布。
        用于调试和监控数据状态。

    入参:
        无。

    返回值:
        dict: 包含rec_max、rec_count、rec_dates、pred_max、pred_count、pred_dates、track_count等字段。
    """
    with session_scope() as session:
        r_max = session.query(func.max(Recommendation.trade_date)).scalar()
        p_max = session.query(func.max(ModelPrediction.trade_date)).scalar()
        t_count = session.query(TrackResult).count()
        r_count = session.query(Recommendation).count()
        p_count = session.query(ModelPrediction).count()
        r_all = session.query(Recommendation.trade_date, func.count()).group_by(Recommendation.trade_date).all()
        p_all = session.query(ModelPrediction.trade_date, func.count()).group_by(ModelPrediction.trade_date).all()
        return {
            "rec_max": str(r_max), "rec_count": r_count, "rec_dates": [{"d": str(r[0]), "c": r[1]} for r in r_all],
            "pred_max": str(p_max), "pred_count": p_count, "pred_dates": [{"d": str(r[0]), "c": r[1]} for r in p_all],
            "track_count": t_count
        }
