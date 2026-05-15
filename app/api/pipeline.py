"""
流水线 API 端点。
提供手动触发 / 查询流水线执行状态的功能。
"""

from datetime import date, timedelta

from fastapi import APIRouter
from loguru import logger

from app.schemas.responses import PipelineTriggerResponse, PipelineRunResult
from app.services.pipeline_service import PipelineService

router = APIRouter()
pipeline_service = PipelineService()


@router.post("/pipeline/run", response_model=PipelineTriggerResponse)
def trigger_pipeline():
    """
    手动触发流水线（自动选择最近交易日）。

    返回:
        - 请求已接受，流水线将在后台执行
        - 可通过 GET /api/pipeline/status 查询执行结果
    """
    today = date.today()
    if today.weekday() >= 5:
        trade_date = today - timedelta(days=today.weekday() - 4)
    else:
        trade_date = today

    # 同步执行流水线（适合单次手动触发）
    result = pipeline_service.run_full_pipeline(trade_date)
    logger.info(f"Pipeline result: overall_status={result['overall_status']}")

    return PipelineTriggerResponse(
        message=f"Pipeline completed with status: {result['overall_status']}",
        trade_date=trade_date,
    )


@router.post("/pipeline/run/{trade_date_str}", response_model=PipelineRunResult)
def run_pipeline_for_date(trade_date_str: str):
    """
    为指定日期执行完整流水线。

    参数:
        trade_date_str: 交易日期，格式 YYYY-MM-DD（如 2026-05-14）
    """
    trade_date = date.fromisoformat(trade_date_str)
    result = pipeline_service.run_full_pipeline(trade_date)
    logger.info(f"Pipeline result for {trade_date}: overall_status={result['overall_status']}")
    return PipelineRunResult(**result)
