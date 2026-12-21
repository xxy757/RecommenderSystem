"""
跟踪 API 端点。
提供 T+1 跟踪查询：命中率、收益统计、详细记录。
"""

from datetime import date

from fastapi import APIRouter, Query

from app.repository import session_scope
from app.repository.track_repo import TrackRepository
from app.schemas.responses import TrackResultOut, TrackSummary

router = APIRouter()


@router.get("/tracking/performance", response_model=TrackSummary)
def get_tracking_performance(
    start_date_str: str = Query(None, description="起始日期 YYYY-MM-DD，默认最早日期"),
    end_date_str: str = Query(None, description="截止日期 YYYY-MM-DD，默认最晚日期"),
):
    """
    获取T+1跟踪性能统计。

    函数作用:
        查询指定日期范围内的T+1跟踪结果，统计命中率、平均收益率等指标。

    入参:
        start_date_str: 起始日期（可选），格式YYYY-MM-DD，默认使用最早日期。
        end_date_str: 截止日期（可选），格式YYYY-MM-DD，默认使用最晚日期。

    返回值:
        TrackSummary: 包含统计数据和详细记录的响应。
    """
    with session_scope() as session:
        repo = TrackRepository(session)
        start = date.fromisoformat(start_date_str) if start_date_str else repo.get_earliest_date()
        end = date.fromisoformat(end_date_str) if end_date_str else repo.get_latest_date()

        if start is None or end is None:
            return TrackSummary(
                total=0, hits=0, hit_rate=0,
                avg_max_return=0, avg_close_return=0,
                start_date=date.today(), end_date=date.today(),
                details=[],
            )

        results = repo.get_by_date_range(start, end)

        if not results:
            return TrackSummary(
                total=0, hits=0, hit_rate=0,
                avg_max_return=0, avg_close_return=0,
                start_date=start, end_date=end,
                details=[],
            )

        total = len(results)
        evaluated = [r for r in results if r.is_hit is not None]
        hits = sum(1 for r in evaluated if r.is_hit == 1)
        valid_max = [r for r in results if r.max_return is not None]
        valid_close = [r for r in results if r.close_return is not None]
        avg_max_ret = sum(r.max_return for r in valid_max) / len(valid_max) if valid_max else 0.0
        avg_close_ret = sum(r.close_return for r in valid_close) / len(valid_close) if valid_close else 0.0

        buyable = [r for r in results if r.is_buyable == 1]
        unbuyable_count = sum(1 for r in results if r.is_buyable == 0)
        buyable_count = len(buyable)
        valid_open_max = [r for r in buyable if r.open_max_return is not None]
        valid_open_close = [r for r in buyable if r.open_close_return is not None]
        avg_open_max_ret = (
            sum(r.open_max_return for r in valid_open_max) / len(valid_open_max)
            if valid_open_max else None
        )
        avg_open_close_ret = (
            sum(r.open_close_return for r in valid_open_close) / len(valid_open_close)
            if valid_open_close else None
        )
        details = [TrackResultOut.model_validate(r) for r in results]

        return TrackSummary(
            total=total,
            hits=hits,
            hit_rate=hits / len(evaluated) if evaluated else 0.0,
            avg_max_return=round(avg_max_ret, 2),
            avg_close_return=round(avg_close_ret, 2),
            buyable_count=buyable_count,
            unbuyable_count=unbuyable_count,
            avg_open_max_return=(
                round(avg_open_max_ret, 2) if avg_open_max_ret is not None else None
            ),
            avg_open_close_return=(
                round(avg_open_close_ret, 2) if avg_open_close_ret is not None else None
            ),
            start_date=start,
            end_date=end,
            details=details,
        )
