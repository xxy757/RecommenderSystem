"""
SQLAlchemy ORM 模型定义 — 6 张核心数据表。
所有表均使用 SQLite 唯一约束保证幂等写入。
"""

from datetime import date as Date, datetime, timezone

from sqlalchemy import (
    Integer, Float, String, Date as SADate, DateTime,
    UniqueConstraint, Index, Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


# ---------------------------------------------------------------------------
# 声明式基类
# ---------------------------------------------------------------------------
class Base(DeclarativeBase):
    """SQLAlchemy 声明式 ORM 基类，所有数据表模型均继承此类。"""
    pass


# ---------------------------------------------------------------------------
# 表1: daily_limit_up —— 涨停板明细
# ---------------------------------------------------------------------------
class DailyLimitUp(Base):
    """涨停板明细表：记录每日涨停个股的封板时间、封单量、连板数等信息。"""
    __tablename__ = "daily_limit_up"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[Date] = mapped_column(SADate, nullable=False, index=True)
    stock_code: Mapped[str] = mapped_column(String(16), nullable=False)
    stock_name: Mapped[str] = mapped_column(String(64), nullable=False)

    limit_up_time: Mapped[str] = mapped_column(String(16), nullable=True)
    limit_up_rank: Mapped[int] = mapped_column(Integer, nullable=True)
    seal_amount: Mapped[float] = mapped_column(Float, nullable=True)
    turn_over: Mapped[float] = mapped_column(Float, nullable=True)
    float_market_cap: Mapped[float] = mapped_column(Float, nullable=True)
    sector: Mapped[str] = mapped_column(String(64), nullable=True)

    open_price: Mapped[float] = mapped_column(Float, nullable=True)
    close_price: Mapped[float] = mapped_column(Float, nullable=True)
    high_price: Mapped[float] = mapped_column(Float, nullable=True)
    low_price: Mapped[float] = mapped_column(Float, nullable=True)
    pre_close: Mapped[float] = mapped_column(Float, nullable=True)
    volume: Mapped[float] = mapped_column(Float, nullable=True)
    amount: Mapped[float] = mapped_column(Float, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint("trade_date", "stock_code", name="uq_daily_limit_up_date_code"),
    )


# ---------------------------------------------------------------------------
# 表2: daily_sentiment —— 市场情绪
# ---------------------------------------------------------------------------
class DailySentiment(Base):
    """市场情绪表：记录每日市场整体情绪指标，包括涨跌家数、炸板率、连板高度等。"""
    __tablename__ = "daily_sentiment"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[Date] = mapped_column(SADate, nullable=False, unique=True)

    up_count: Mapped[int] = mapped_column(Integer, nullable=True)
    down_count: Mapped[int] = mapped_column(Integer, nullable=True)
    limit_up_count: Mapped[int] = mapped_column(Integer, nullable=True)
    limit_down_count: Mapped[int] = mapped_column(Integer, nullable=True)
    blinked_count: Mapped[int] = mapped_column(Integer, nullable=True)
    max_board_height: Mapped[int] = mapped_column(Integer, nullable=True)

    blink_rate: Mapped[float] = mapped_column(Float, nullable=True)
    market_sent_idx: Mapped[float] = mapped_column(Float, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


# ---------------------------------------------------------------------------
# 表3: stock_features —— 个股特征
# ---------------------------------------------------------------------------
class StockFeatures(Base):
    """个股特征表：记录每只涨停个股的多维特征数据，用于模型训练与预测。"""
    __tablename__ = "stock_features"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[Date] = mapped_column(SADate, nullable=False, index=True)
    stock_code: Mapped[str] = mapped_column(String(16), nullable=False)
    stock_name: Mapped[str] = mapped_column(String(64), nullable=False)

    board_time_minutes: Mapped[int] = mapped_column(Integer, nullable=True)
    seal_strength: Mapped[float] = mapped_column(Float, nullable=True)
    is_first_board: Mapped[int] = mapped_column(Integer, nullable=True)
    board_height: Mapped[int] = mapped_column(Integer, nullable=True)

    turnover_rate: Mapped[float] = mapped_column(Float, nullable=True)
    volume_ratio: Mapped[float] = mapped_column(Float, nullable=True)
    sector_strength: Mapped[float] = mapped_column(Float, nullable=True)

    gap_pct: Mapped[float] = mapped_column(Float, nullable=True)
    day_range_pct: Mapped[float] = mapped_column(Float, nullable=True)

    prev_limit_up_count: Mapped[int] = mapped_column(Integer, nullable=True)
    prev_blink_rate: Mapped[float] = mapped_column(Float, nullable=True)
    prev_market_sent_idx: Mapped[float] = mapped_column(Float, nullable=True)

    label: Mapped[int] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint("trade_date", "stock_code", name="uq_features_date_code"),
    )


# ---------------------------------------------------------------------------
# 表4: model_predictions —— 模型预测评分
# ---------------------------------------------------------------------------
class ModelPrediction(Base):
    """模型预测表：存储 LightGBM 模型对每只个股的涨停概率预测结果。"""
    __tablename__ = "model_predictions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[Date] = mapped_column(SADate, nullable=False, index=True)
    stock_code: Mapped[str] = mapped_column(String(16), nullable=False)
    stock_name: Mapped[str] = mapped_column(String(64), nullable=False)

    limit_up_prob: Mapped[float] = mapped_column(Float, nullable=False)
    raw_score: Mapped[float] = mapped_column(Float, nullable=True)
    calibration_method: Mapped[str] = mapped_column(String(32), nullable=True)
    model_version: Mapped[str] = mapped_column(String(32), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint("trade_date", "stock_code", name="uq_predictions_date_code"),
    )


# ---------------------------------------------------------------------------
# 表5: recommendations —— LLM 推荐结果
# ---------------------------------------------------------------------------
class Recommendation(Base):
    """LLM推荐表：存储 DeepSeek 大模型综合分析后给出的个股推荐及理由、风险提示。"""
    __tablename__ = "recommendations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[Date] = mapped_column(SADate, nullable=False, index=True)
    stock_code: Mapped[str] = mapped_column(String(16), nullable=False)
    stock_name: Mapped[str] = mapped_column(String(64), nullable=False)

    reason: Mapped[str] = mapped_column(Text, nullable=True)
    risk: Mapped[str] = mapped_column(Text, nullable=True)
    model_prob: Mapped[float] = mapped_column(Float, nullable=True)
    rank: Mapped[int] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint("trade_date", "stock_code", name="uq_recommendations_date_code"),
    )


# ---------------------------------------------------------------------------
# 表6: track_results —— 跟踪结果
# ---------------------------------------------------------------------------
class TrackResult(Base):
    """跟踪结果表：记录推荐个股在 T+1 日的实际表现，包括最大收益、收盘收益、是否涨停等。"""
    __tablename__ = "track_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rec_date: Mapped[Date] = mapped_column(SADate, nullable=False, index=True)
    track_date: Mapped[Date] = mapped_column(SADate, nullable=False)
    stock_code: Mapped[str] = mapped_column(String(16), nullable=False)
    stock_name: Mapped[str] = mapped_column(String(64), nullable=False)

    open_price: Mapped[float] = mapped_column(Float, nullable=True)
    high_price: Mapped[float] = mapped_column(Float, nullable=True)
    close_price: Mapped[float] = mapped_column(Float, nullable=True)
    low_price: Mapped[float] = mapped_column(Float, nullable=True)
    max_return: Mapped[float] = mapped_column(Float, nullable=True)
    close_return: Mapped[float] = mapped_column(Float, nullable=True)
    open_max_return: Mapped[float] = mapped_column(Float, nullable=True)
    open_close_return: Mapped[float] = mapped_column(Float, nullable=True)
    is_buyable: Mapped[int] = mapped_column(Integer, nullable=True)
    buyability_reason: Mapped[str] = mapped_column(String(32), nullable=True)
    is_hit: Mapped[int] = mapped_column(Integer, nullable=True)

    rec_rank: Mapped[int] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint("rec_date", "track_date", "stock_code", name="uq_track_results"),
    )


# ---------------------------------------------------------------------------
# 表7: model_ab_track_results —— 纯模型 Top-N 对照跟踪结果（XUE-20 / F-7）
# ---------------------------------------------------------------------------
class ModelABTrackResult(Base):
    """纯模型 Top-N 策略 T+1 跟踪明细：与 track_results 物理隔离，用于 LLM 终审 A/B 对照。"""
    __tablename__ = "model_ab_track_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rec_date: Mapped[Date] = mapped_column(SADate, nullable=False, index=True)
    track_date: Mapped[Date] = mapped_column(SADate, nullable=False)
    strategy: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    stock_code: Mapped[str] = mapped_column(String(16), nullable=False)
    stock_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_prob: Mapped[float] = mapped_column(Float, nullable=True)
    rank: Mapped[int] = mapped_column(Integer, nullable=True)

    open_price: Mapped[float] = mapped_column(Float, nullable=True)
    high_price: Mapped[float] = mapped_column(Float, nullable=True)
    close_price: Mapped[float] = mapped_column(Float, nullable=True)
    low_price: Mapped[float] = mapped_column(Float, nullable=True)
    max_return: Mapped[float] = mapped_column(Float, nullable=True)
    close_return: Mapped[float] = mapped_column(Float, nullable=True)
    open_max_return: Mapped[float] = mapped_column(Float, nullable=True)
    open_close_return: Mapped[float] = mapped_column(Float, nullable=True)
    is_buyable: Mapped[int] = mapped_column(Integer, nullable=True)
    buyability_reason: Mapped[str] = mapped_column(String(32), nullable=True)
    is_hit: Mapped[int] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint(
            "rec_date", "track_date", "strategy", "stock_code",
            name="uq_model_ab_track_results",
        ),
    )


# ---------------------------------------------------------------------------
# 表8: backtest_daily —— 组合级日频回测与双基准净值（XUE-20 / F-6）
# ---------------------------------------------------------------------------
class BacktestDaily(Base):
    """组合级日频净值与回撤表：涵盖 LLM、纯模型 Top-3、全买涨停池与沪深 300 基准。"""
    __tablename__ = "backtest_daily"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rec_date: Mapped[Date] = mapped_column(SADate, nullable=False, index=True)
    track_date: Mapped[Date] = mapped_column(SADate, nullable=False)
    strategy: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    cost_bps: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    total_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    buyable_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unbuyable_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    evaluated_hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    daily_return: Mapped[float] = mapped_column(Float, nullable=True)
    gross_daily_return: Mapped[float] = mapped_column(Float, nullable=True)
    legacy_close_return: Mapped[float] = mapped_column(Float, nullable=True)
    nav: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    drawdown: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint(
            "rec_date", "track_date", "strategy", "cost_bps",
            name="uq_backtest_daily",
        ),
    )
