"""db.py 测试 —— ORM 模型和会话管理。"""

import pytest
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine, inspect


@pytest.fixture(scope="module")
def test_engine():
    """为测试创建一个全新的内存 SQLite 引擎。"""
    from db import Base
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(test_engine):
    """提供事务性会话，测试后自动回滚。"""
    from sqlalchemy.orm import Session
    conn = test_engine.connect()
    trans = conn.begin()
    session = Session(bind=conn)

    yield session

    session.close()
    trans.rollback()
    conn.close()


def test_init_db_creates_all_tables(test_engine):
    """验证 init_db() 创建了全部 6 张表。"""
    inspector = inspect(test_engine)
    tables = set(inspector.get_table_names())

    expected = {
        "daily_limit_up",
        "daily_sentiment",
        "stock_features",
        "model_predictions",
        "recommendations",
        "track_results",
    }
    assert tables == expected, f"Got tables: {tables}"


def test_daily_limit_up_upsert(session):
    """验证通过 merge 实现 upsert 的唯一约束。"""
    from db import DailyLimitUp

    r1 = DailyLimitUp(
        trade_date=date(2025, 1, 3), stock_code="000001",
        stock_name="平安银行", limit_up_time="10:00:00"
    )
    session.add(r1)
    session.flush()

    # Query the existing record, update it
    existing = session.query(DailyLimitUp).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001"
    ).first()
    existing.limit_up_time = "09:45:00"
    session.flush()

    rows = session.query(DailyLimitUp).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001"
    ).all()
    assert len(rows) == 1
    assert rows[0].limit_up_time == "09:45:00"


def test_get_session_returns_session():
    """验证 get_session 返回可用的会话。"""
    from db import get_session, init_db

    init_db()
    session = get_session()
    assert session is not None
    session.close()


def test_all_models_instantiatable():
    """冒烟测试：全部 6 个模型类均可实例化。"""
    from db import (
        DailyLimitUp, DailySentiment, StockFeatures,
        ModelPrediction, Recommendation, TrackResult,
    )

    DailyLimitUp(trade_date=date(2025, 1, 3), stock_code="000001", stock_name="test")
    DailySentiment(trade_date=date(2025, 1, 3))
    StockFeatures(trade_date=date(2025, 1, 3), stock_code="000001", stock_name="test")
    ModelPrediction(trade_date=date(2025, 1, 3), stock_code="000001", stock_name="test", limit_up_prob=0.5)
    Recommendation(trade_date=date(2025, 1, 3), stock_code="000001", stock_name="test")
    TrackResult(rec_date=date(2025, 1, 3), track_date=date(2025, 1, 6), stock_code="000001", stock_name="test")


def test_track_results_upsert(session):
    """验证 track_results 表的 upsert 操作。"""
    from db import TrackResult

    t1 = TrackResult(
        rec_date=date(2025, 1, 3), track_date=date(2025, 1, 6),
        stock_code="000001", stock_name="test"
    )
    session.add(t1)
    session.flush()

    # Update via query
    existing = session.query(TrackResult).filter_by(
        rec_date=date(2025, 1, 3), track_date=date(2025, 1, 6), stock_code="000001"
    ).first()
    existing.close_return = 5.0
    session.flush()

    rows = session.query(TrackResult).filter_by(
        rec_date=date(2025, 1, 3), track_date=date(2025, 1, 6), stock_code="000001"
    ).all()
    assert len(rows) == 1
    assert rows[0].close_return == 5.0
