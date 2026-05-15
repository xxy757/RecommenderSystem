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
        hits = sum(1 for r in results if r.is_hit == 1)
        valid_max = [r for r in results if r.max_return is not None]
        valid_close = [r for r in results if r.close_return is not None]
        avg_max_ret = sum(r.max_return for r in valid_max) / len(valid_max) if valid_max else 0.0
        avg_close_ret = sum(r.close_return for r in valid_close) / len(valid_close) if valid_close else 0.0
        details = [TrackResultOut.model_validate(r) for r in results]

        return TrackSummary(
            total=total,
            hits=hits,
            hit_rate=hits / total if total > 0 else 0.0,
            avg_max_return=round(avg_max_ret, 2),
            avg_close_return=round(avg_close_ret, 2),
            start_date=start,
            end_date=end,
            details=details,
        )
