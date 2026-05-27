"""
推荐 API 端点。
提供今日推荐查询和历史推荐查询。
"""

from datetime import date

from fastapi import APIRouter, Query
from sqlalchemy import func

from app.repository import session_scope
from app.repository.recommendation_repo import RecommendationRepository
from app.repository.sentiment_repo import SentimentRepository
from typing import List

from app.schemas.responses import (
    RecommendationOut,
    TodayRecommendations,
)

router = APIRouter()


@router.get("/recommendations/dates", response_model=List[str])
def get_recommendation_dates():
    with session_scope() as session:
        rec_repo = RecommendationRepository(session)
        rows = rec_repo.get_all_dates()
        return [str(r[0]) for r in rows]


@router.get("/recommendations/today", response_model=TodayRecommendations)
def get_today_recommendations():
    """
    获取最新推荐日期的今日精选推荐。

    函数作用:
        查询数据库中最新推荐日期的LLM推荐列表及当日市场情绪摘要。

    入参:
        无。

    返回值:
        TodayRecommendations: 包含推荐日期、推荐列表和市场情绪的响应。
    """
    with session_scope() as session:
        rec_repo = RecommendationRepository(session)
        sentiment_repo = SentimentRepository(session)

        # 查找最新推荐日期
        latest_date = rec_repo.get_latest_date()
        if latest_date is None:
            return TodayRecommendations(
                trade_date=date.today(),
                recommendations=[],
            )

        # 获取推荐
        recs = rec_repo.get_by_date(latest_date)
        recommendations = [RecommendationOut.model_validate(r) for r in recs]

        # 获取市场情绪（在 session 关闭前提取属性值，防止 DetachedInstanceError）
        sentiment = sentiment_repo.get_by_date(latest_date)
        sentiment_data = {
            "limit_up_count": sentiment.limit_up_count,
            "limit_down_count": sentiment.limit_down_count,
            "blink_rate": sentiment.blink_rate,
            "max_board_height": sentiment.max_board_height,
        } if sentiment else {}

    return TodayRecommendations(
        trade_date=latest_date,
        recommendations=recommendations,
        **sentiment_data,
    )


@router.get("/recommendations/date/{trade_date_str}", response_model=List[RecommendationOut])
def get_recommendations_by_date(trade_date_str: str):
    """
    获取指定日期的LLM推荐。

    函数作用:
        查询指定交易日期的LLM推荐列表。

    入参:
        trade_date_str: 交易日期，格式YYYY-MM-DD。

    返回值:
        List[RecommendationOut]: 推荐对象列表。
    """
    trade_date = date.fromisoformat(trade_date_str)
    with session_scope() as session:
        rec_repo = RecommendationRepository(session)
        recs = rec_repo.get_by_date(trade_date)
        return [RecommendationOut.model_validate(r) for r in recs]
