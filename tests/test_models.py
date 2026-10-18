"""app/models 测试 —— ORM 表定义、建表与 upsert（对应旧 test_db.py）。"""

import pytest
from datetime import date

from sqlalchemy import inspect

from app.models.orm import (
    DailyLimitUp, DailySentiment, StockFeatures,
    ModelPrediction, Recommendation, TrackResult,
)
from app.models.database import upsert


def test_create_all_tables(test_engine):
    """验证建表后内存库中恰好存在全部 6 张表。"""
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


def test_all_models_instantiatable():
    """冒烟测试：全部 6 个模型类均可实例化。"""
    DailyLimitUp(trade_date=date(2025, 1, 3), stock_code="000001", stock_name="test")
    DailySentiment(trade_date=date(2025, 1, 3))
    StockFeatures(trade_date=date(2025, 1, 3), stock_code="000001", stock_name="test")
    ModelPrediction(trade_date=date(2025, 1, 3), stock_code="000001", stock_name="test", limit_up_prob=0.5)
    Recommendation(trade_date=date(2025, 1, 3), stock_code="000001", stock_name="test")
    TrackResult(rec_date=date(2025, 1, 3), track_date=date(2025, 1, 6), stock_code="000001", stock_name="test")


def test_daily_limit_up_upsert(session):
    """验证 upsert 幂等：同 (trade_date, stock_code) 二次写入是更新而非新增。"""
    values = {
        "trade_date": date(2025, 1, 3), "stock_code": "000001",
        "stock_name": "平安银行", "limit_up_time": "10:00:00",
    }
    upsert(session, DailyLimitUp, values, ["trade_date", "stock_code"])

    updated = {**values, "limit_up_time": "09:45:00"}
    upsert(session, DailyLimitUp, updated, ["trade_date", "stock_code"])

    rows = session.query(DailyLimitUp).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001"
    ).all()
    assert len(rows) == 1
    assert rows[0].limit_up_time == "09:45:00"


def test_track_results_upsert(session):
    """验证 track_results 表的 upsert 幂等。"""
    values = {
        "rec_date": date(2025, 1, 3), "track_date": date(2025, 1, 6),
        "stock_code": "000001", "stock_name": "test",
    }
    upsert(session, TrackResult, values, ["rec_date", "track_date", "stock_code"])

    updated = {**values, "close_return": 5.0}
    upsert(session, TrackResult, updated, ["rec_date", "track_date", "stock_code"])

    rows = session.query(TrackResult).filter_by(
        rec_date=date(2025, 1, 3), track_date=date(2025, 1, 6), stock_code="000001"
    ).all()
    assert len(rows) == 1
    assert rows[0].close_return == 5.0


def test_unique_constraint_names(test_engine):
    """验证关键表的唯一约束存在（幂等写入的前提）。"""
    inspector = inspect(test_engine)
    uq_limit_up = inspector.get_unique_constraints("daily_limit_up")
    uq_features = inspector.get_unique_constraints("stock_features")
    assert any(set(c["column_names"]) == {"trade_date", "stock_code"} for c in uq_limit_up)
    assert any(set(c["column_names"]) == {"trade_date", "stock_code"} for c in uq_features)
