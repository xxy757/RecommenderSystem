"""
组合回测与 LLM vs 纯模型 A/B 对照 API 端点（XUE-20 / F-6 / F-7）。
仅经由 BacktestService 只读查询，不直接导入 repository 或 ORM。
"""

from datetime import date
from typing import Optional

from fastapi import APIRouter, Query

from app.schemas.responses import BacktestSummary
from app.services.backtest_service import BacktestService

router = APIRouter()


@router.get("/backtest/summary", response_model=BacktestSummary)
def get_backtest_summary(
    start_date_str: Optional[str] = Query(None, description="起始推荐日 YYYY-MM-DD"),
    end_date_str: Optional[str] = Query(None, description="截止推荐日 YYYY-MM-DD"),
    cost_bps: float = Query(0.0, ge=0.0, le=200.0, description="双边交易成本基点（如 0 或 15）"),
):
    """获取组合级双基准回测净值曲线与 LLM vs 纯模型 Top-3 对照指标。"""
    start = date.fromisoformat(start_date_str) if start_date_str else None
    end = date.fromisoformat(end_date_str) if end_date_str else None
    return BacktestService().get_summary(start_date=start, end_date=end, cost_bps=cost_bps)
