"""
FastAPI 路由注册中心。
所有 API 端点在此统一收集并注册。
"""

from fastapi import APIRouter

from app.api.pipeline import router as pipeline_router
from app.api.recommendations import router as recommendations_router
from app.api.predictions import router as predictions_router
from app.api.tracking import router as tracking_router
from app.api.backtest import router as backtest_router
from app.api.debug import router as debug_router

# 主路由器（挂载到 /api 前缀）
api_router = APIRouter(prefix="/api")

api_router.include_router(pipeline_router, tags=["流水线"])
api_router.include_router(recommendations_router, tags=["推荐"])
api_router.include_router(predictions_router, tags=["预测"])
api_router.include_router(tracking_router, tags=["跟踪"])
api_router.include_router(backtest_router, tags=["回测"])
api_router.include_router(debug_router, tags=["调试"])
