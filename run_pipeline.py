"""
一次性流水线运行入口（CLI）。
Usage:
    python run_pipeline.py                     # 自动选择最近交易日
    python run_pipeline.py --date 2026-05-14   # 指定日期
    python run_pipeline.py --date 2026-05-14 --snapshot-id <id>

最终 stdout 输出一行机器可读 JSON 结果；日志走 stderr。
"""

import argparse
import json
import os
import sys
from datetime import datetime

from app.config import LOG_LEVEL, LOG_FILE
from app.utils.logging_config import setup_logging

setup_logging(LOG_LEVEL, LOG_FILE)

from loguru import logger
from app.services.pipeline_service import PipelineService


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def main():
    """解析命令行参数并执行流水线。"""
    parser = argparse.ArgumentParser(description="运行 StockAdvisor 完整流水线")
    parser.add_argument(
        "--date", type=str, default=None,
        help="目标交易日，格式 YYYY-MM-DD。不指定则自动选择最近交易日。"
    )
    parser.add_argument(
        "--snapshot-id", type=str, default=None,
        help="已发布的 daily_bars 批次号（也可由 HUB_SNAPSHOT_ID 提供）"
    )
    parser.add_argument(
        "--from-hub", action="store_true", default=False,
        help="仅复用 Go 中台已发布数据，禁止调用 AKShare"
    )
    args = parser.parse_args()

    from app.utils.trade_date import validate_pipeline_date, get_effective_trade_date

    snapshot_id = args.snapshot_id or os.getenv("HUB_SNAPSHOT_ID") or None

    # ---- 确定目标交易日 ----
    if args.date:
        trade_date = datetime.strptime(args.date, "%Y-%m-%d").date()

        is_valid, msg = validate_pipeline_date(trade_date)
        if not is_valid:
            logger.error(msg)
            _emit({
                "trade_date": trade_date.isoformat(),
                "overall_status": "error",
                "snapshot_id": snapshot_id,
                "steps": [{"step": "Validate Date", "status": "error", "message": msg}],
            })
            sys.exit(1)
        if msg:
            logger.warning(msg)
    else:
        trade_date = get_effective_trade_date()

    logger.info(f"交易日: {trade_date}")

    # ---- 执行流水线 ----
    service = PipelineService()
    import inspect

    try:
        params = inspect.signature(service.run_full_pipeline).parameters
    except (TypeError, ValueError):
        params = {}
    accepts_from_hub = "from_hub" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    if accepts_from_hub:
        result = service.run_full_pipeline(
            trade_date, snapshot_id=snapshot_id, from_hub=args.from_hub
        )
    else:
        result = service.run_full_pipeline(trade_date, snapshot_id=snapshot_id)

    payload = {
        "trade_date": result["trade_date"].isoformat() if hasattr(result["trade_date"], "isoformat") else str(result["trade_date"]),
        "overall_status": result["overall_status"],
        "steps": result["steps"],
    }
    if result.get("snapshot_id"):
        payload["snapshot_id"] = result["snapshot_id"]

    # ---- 输出结果摘要到日志 + 机器可读 JSON 到 stdout ----
    logger.info("=" * 50)
    logger.info(f"流水线完成: {trade_date} (状态: {result['overall_status']})")
    for step in result["steps"]:
        status_icon = {
            "success": "✓", "partial": "◐", "warning": "⚠",
            "skipped": "↷", "blocked": "⛔", "error": "✗",
        }.get(step["status"], "?")
        logger.info(f"  {status_icon} {step['step']}: {step['message']}")
    logger.info("=" * 50)
    _emit(payload)
    has_error_step = any(step.get("status") == "error" for step in result["steps"])
    if result["overall_status"] == "error" or has_error_step:
        sys.exit(1)


if __name__ == "__main__":
    main()
