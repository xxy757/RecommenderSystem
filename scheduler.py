"""
APScheduler 后台定时调度器。
每个交易日 15:45 自动运行完整流水线。
所有流水线逻辑委托给 PipelineService 统一执行。
"""

from datetime import date
from loguru import logger

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import SCHEDULE_TIME, LOG_LEVEL, LOG_FILE
from app.utils.logging_config import setup_logging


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


def start_scheduler() -> BackgroundScheduler:
    """
    启动 APScheduler 后台调度器。

    在每个交易日的 SCHEDULE_TIME 时间执行 run_daily_pipeline。
    返回调度器实例，调用方负责在进程退出时关闭。
    """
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
    # 直接启动调度器，阻塞主线程直到被中断
    scheduler = start_scheduler()
    try:
        import time
        while True:
            time.sleep(60)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")
