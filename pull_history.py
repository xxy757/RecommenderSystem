"""
历史数据批量回填脚本。
按日期范围批量拉取历史交易数据并跑完整流水线。
Usage: python pull_history.py
"""

from datetime import date
from loguru import logger

from app.config import LOG_LEVEL, LOG_FILE
from app.utils.logging_config import setup_logging

setup_logging(LOG_LEVEL, LOG_FILE)

from app.services.pipeline_service import PipelineService


def main():
    # 要回填的日期列表（上次已有数据到 5/11，从 5/12 开始）
    dates = [
        date(2026, 5, 12),
        date(2026, 5, 13),
    ]

    logger.info("=" * 50)
    logger.info("历史数据批量回填")
    logger.info("=" * 50)

    service = PipelineService()
    for d in dates:
        logger.info(f"\n>>> Processing {d}")
        result = service.run_full_pipeline(d)
        logger.info(f"  Status: {result['overall_status']}")
        for step in result["steps"]:
            icon = {"success": "✓", "warning": "⚠", "error": "✗"}.get(step["status"], "?")
            logger.info(f"    {icon} {step['step']}: {step['message']}")

    logger.info("\n" + "=" * 50)
    logger.info("历史数据回填完成!")
    logger.info("=" * 50)


if __name__ == "__main__":
    main()
