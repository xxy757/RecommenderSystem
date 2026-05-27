"""
一次性流水线运行入口（CLI）。
Usage:
    python run_pipeline.py                     # 自动选择最近交易日
    python run_pipeline.py --date 2026-05-14   # 指定日期
"""

import argparse
import sys
from datetime import datetime

from app.config import LOG_LEVEL, LOG_FILE
from app.utils.logging_config import setup_logging

setup_logging(LOG_LEVEL, LOG_FILE)

from loguru import logger
from app.services.pipeline_service import PipelineService


def main():
    """解析命令行参数并执行流水线。"""
    parser = argparse.ArgumentParser(description="运行 StockAdvisor 完整流水线")
    parser.add_argument(
        "--date", type=str, default=None,
        help="目标交易日，格式 YYYY-MM-DD。不指定则自动选择最近交易日。"
    )
    args = parser.parse_args()

    from app.utils.trade_date import validate_pipeline_date, get_effective_trade_date

    # ---- 确定目标交易日 ----
    if args.date:
        trade_date = datetime.strptime(args.date, "%Y-%m-%d").date()

        is_valid, msg = validate_pipeline_date(trade_date)
        if not is_valid:
            logger.error(msg)
            sys.exit(1)
        if msg:
            logger.warning(msg)
    else:
        trade_date = get_effective_trade_date()

    logger.info(f"交易日: {trade_date}")

    # ---- 执行流水线 ----
    service = PipelineService()
    result = service.run_full_pipeline(trade_date)

    # ---- 输出结果摘要 ----
    logger.info("=" * 50)
    logger.info(f"流水线完成: {trade_date} (状态: {result['overall_status']})")
    for step in result["steps"]:
        status_icon = {"success": "✓", "warning": "⚠", "error": "✗"}.get(step["status"], "?")
        logger.info(f"  {status_icon} {step['step']}: {step['message']}")
    logger.info("=" * 50)
    logger.info("打开 http://localhost:8501 查看 Streamlit 看板")
    logger.info("或 http://localhost:8000/docs 查看 API 文档")


if __name__ == "__main__":
    main()
