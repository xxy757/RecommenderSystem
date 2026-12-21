"""
StockAdvisor FastAPI 后端服务入口。
提供 REST API + 集成定时调度器。
启动方式:
    python -m app.main
    uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
"""

import os
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

from app.config import (
    LOG_LEVEL,
    LOG_FILE,
    SCHEDULE_TIME,
    ENABLE_EMBEDDED_SCHEDULER,
)
from app.utils.logging_config import setup_logging
from app.api.router import api_router


# ===========================================================================
# 应用生命周期（启动/关闭时执行的初始化与清理逻辑）
# ===========================================================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    FastAPI 生命周期管理器。
    启动时: 初始化日志、数据库、启动调度器。
    关闭时: 关闭调度器、清理资源。
    """
    # ---- 启动阶段 ----
    setup_logging(LOG_LEVEL, LOG_FILE)
    logger.info("==========================================")
    logger.info("  StockAdvisor Backend Starting...")
    logger.info("==========================================")

    from app.models.database import init_db, get_session
    init_db()
    # 启动时快速校验：检查关键表是否有数据
    from app.models.orm import TrackResult, DailyLimitUp
    from sqlalchemy import func
    s = get_session()
    logger.info(f"Database integrity: limit_up={s.query(DailyLimitUp).count()}, track_results={s.query(TrackResult).count()}")
    earliest = s.query(func.min(TrackResult.rec_date)).scalar()
    logger.info(f"Database integrity: track_results earliest={earliest}")
    s.close()
    logger.info("Database initialized")

    # APScheduler 内置调度默认关闭，统一由 Go Data Hub 调度
    import app.config as app_config

    embedded_enabled = (
        bool(ENABLE_EMBEDDED_SCHEDULER)
        or bool(getattr(app_config, "ENABLE_EMBEDDED_SCHEDULER", False))
        or os.getenv("ENABLE_EMBEDDED_SCHEDULER", "").strip().lower() == "true"
    )
    if not embedded_enabled:
        app.state.scheduler = None
        logger.info(
            "Embedded scheduler disabled (ENABLE_EMBEDDED_SCHEDULER=false); "
            "scheduling is owned by Go Data Hub"
        )
    else:
        try:
            from apscheduler.schedulers.background import BackgroundScheduler
            from apscheduler.triggers.cron import CronTrigger

            hour, minute = SCHEDULE_TIME.split(":")
            scheduler = BackgroundScheduler()
            scheduler.add_job(
                _run_daily_pipeline,
                trigger=CronTrigger(day_of_week="mon-fri", hour=int(hour), minute=int(minute)),
                id="daily_pipeline",
                name="Daily StockAdvisor Pipeline",
                replace_existing=True,
            )
            scheduler.start()
            logger.info(f"Scheduler started — will run at {SCHEDULE_TIME} on trading days")
            app.state.scheduler = scheduler
        except ImportError:
            app.state.scheduler = None
            logger.warning("APScheduler not installed, skipping scheduled pipeline")

    yield

    # ---- 关闭阶段 ----
    logger.info("Shutting down StockAdvisor...")
    scheduler = getattr(app.state, "scheduler", None)
    if scheduler:
        scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")


def _run_daily_pipeline():
    """调度器回调：每日定时执行完整流水线。"""
    from datetime import date
    from app.services.pipeline_service import PipelineService

    trade_date = date.today()
    logger.info(f"Scheduler triggered: running pipeline for {trade_date}")
    service = PipelineService()
    result = service.run_full_pipeline(trade_date)
    logger.info(f"Scheduled pipeline done: status={result['overall_status']}")


# ===========================================================================
# FastAPI 应用实例
# ===========================================================================

app = FastAPI(
    title="StockAdvisor API",
    description="A股涨停板策略 AI 推荐系统后端服务",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS 中间件（允许前端跨域访问）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册 API 路由
app.include_router(api_router)


# ===========================================================================
# 根路由（健康检查 + API 文档入口）
# ===========================================================================

@app.get("/")
def root():
    """API 服务状态检查 + API 文档入口。"""
    return {
        "service": "StockAdvisor API",
        "version": "1.0.0",
        "status": "running",
        "docs": "/docs",
        "endpoints": {
            "pipeline": "/api/pipeline/run",
            "recommendations": "/api/recommendations/today",
            "predictions": "/api/predictions/top",
            "tracking": "/api/tracking/performance",
        },
    }
