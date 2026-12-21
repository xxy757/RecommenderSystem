"""DEPRECATED: APScheduler 后台定时调度器。

旧版 Python 侧定时器已由 Go Data Hub 单调度器取代。默认禁止启动；
仅在显式传入 ``--allow-legacy`` 或设置 ``ALLOW_LEGACY_SCHEDULER=true``
时保留临时兼容运行能力。
"""

import argparse
import os
import sys
from datetime import date

from loguru import logger

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import SCHEDULE_TIME, LOG_LEVEL, LOG_FILE
from app.utils.logging_config import setup_logging

DEPRECATION_MESSAGE = (
    "scheduler.py is deprecated; use Go Data Hub scheduler or pass "
    "--allow-legacy / ALLOW_LEGACY_SCHEDULER=true"
)


def run_daily_pipeline() -> None:
    """
    每日流水线回调函数。
    由调度器在每个交易日自动调用。
    """
    from app.services.pipeline_service import PipelineService

    trade_date = date.today()
    logger.info(f"=== Scheduler triggered: running daily pipeline for {trade_date} ===")

    service = PipelineService()
    result = service.run_full_pipeline(trade_date)

    logger.info(f"Daily pipeline completed: status={result['overall_status']}")


def start_scheduler(allow_legacy: bool = False) -> BackgroundScheduler:
    """
    启动 APScheduler 后台调度器（已废弃）。

    默认拒绝启动并抛出 RuntimeError；仅当 ``allow_legacy=True`` 或环境变量
    ``ALLOW_LEGACY_SCHEDULER=true`` 时允许旧版兼容运行。
    """
    if not (
        allow_legacy
        or os.getenv("ALLOW_LEGACY_SCHEDULER", "false").lower() == "true"
    ):
        logger.error(DEPRECATION_MESSAGE)
        raise RuntimeError(DEPRECATION_MESSAGE)

    setup_logging(LOG_LEVEL, LOG_FILE)

    hour, minute = SCHEDULE_TIME.split(":")
    scheduler = BackgroundScheduler()

    scheduler.add_job(
        run_daily_pipeline,
        trigger=CronTrigger(
            day_of_week="mon-fri",
            hour=int(hour),
            minute=int(minute),
        ),
        id="daily_pipeline",
        name="Daily StockAdvisor Pipeline",
        replace_existing=True,
    )

    scheduler.start()
    logger.info(f"Scheduler started — will run at {SCHEDULE_TIME} on trading days")
    return scheduler


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="DEPRECATED legacy APScheduler entrypoint; Go Data Hub owns scheduling."
    )
    parser.add_argument(
        "--allow-legacy",
        action="store_true",
        default=False,
        help="显式允许已废弃的 Python 定时调度器启动",
    )
    args = parser.parse_args()
    try:
        scheduler = start_scheduler(allow_legacy=args.allow_legacy)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)

    try:
        import time
        while True:
            time.sleep(60)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")
