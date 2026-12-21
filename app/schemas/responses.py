"""
Pydantic 响应模型 — 定义 API 返回的数据结构。
所有 API 端点均返回 Pydantic 模型对象，FastAPI 自动序列化为 JSON。
"""

from datetime import date
from typing import Optional, List
from pydantic import BaseModel


# ---------------------------------------------------------------------------
# 推荐相关
# ---------------------------------------------------------------------------
class RecommendationOut(BaseModel):
    """单条 LLM 推荐结果"""
    stock_code: str
    stock_name: str
    rank: int
    reason: Optional[str] = None
    risk: Optional[str] = None
    model_prob: Optional[float] = None

    class Config:
        from_attributes = True


class TodayRecommendations(BaseModel):
    """今日推荐页面汇总数据"""
    trade_date: date
    recommendations: List[RecommendationOut]
    limit_up_count: Optional[int] = None
    limit_down_count: Optional[int] = None
    blink_rate: Optional[float] = None
    max_board_height: Optional[int] = None


# ---------------------------------------------------------------------------
# 预测相关
# ---------------------------------------------------------------------------
class PredictionOut(BaseModel):
    """单条模型预测结果"""
    rank: int
    stock_code: str
    stock_name: str
    limit_up_prob: float
    raw_score: Optional[float] = None
    calibration_method: Optional[str] = None

    class Config:
        from_attributes = True


class PredictionList(BaseModel):
    """模型预测排行列表"""
    trade_date: date
    total_count: int
    top_predictions: List[PredictionOut]


# ---------------------------------------------------------------------------
# 跟踪相关
# ---------------------------------------------------------------------------
class TrackResultOut(BaseModel):
    """单条跟踪结果"""
    rec_date: date
    track_date: date
    stock_code: str
    stock_name: str
    rec_rank: Optional[int] = None
    open_price: Optional[float] = None
    low_price: Optional[float] = None
    max_return: Optional[float] = None
    close_return: Optional[float] = None
    open_max_return: Optional[float] = None
    open_close_return: Optional[float] = None
    is_buyable: Optional[int] = None
    buyability_reason: Optional[str] = None
    is_hit: Optional[int] = None

    class Config:
        from_attributes = True


class TrackSummary(BaseModel):
    """跟踪汇总统计"""
    total: int
    hits: int
    hit_rate: float
    avg_max_return: float
    avg_close_return: float
    buyable_count: int = 0
    unbuyable_count: int = 0
    avg_open_max_return: Optional[float] = None
    avg_open_close_return: Optional[float] = None
    start_date: date
    end_date: date
    details: List[TrackResultOut]


# ---------------------------------------------------------------------------
# 流水线相关
# ---------------------------------------------------------------------------
class PipelineStepResult(BaseModel):
    """单个流水线步骤的执行结果"""
    step: str
    status: str  # success / warning / error / skipped
    message: str


class PipelineRunResult(BaseModel):
    """完整流水线执行结果"""
    trade_date: date
    steps: List[PipelineStepResult]
    overall_status: str  # success / partial / error


class PipelineTriggerResponse(BaseModel):
    """触发流水线的响应"""
    message: str
    trade_date: date


# ---------------------------------------------------------------------------
# 监控相关
# ---------------------------------------------------------------------------
class TableStats(BaseModel):
    """单张数据表的行数统计"""
    table_name: str
    row_count: int


class DataMonitor(BaseModel):
    """数据监控面板汇总"""
    table_stats: List[TableStats]
