"""features.py 测试 —— 无未来泄露的特征计算。"""

import pytest
from datetime import date

import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.fixture(scope="module")
def test_engine():
    """Fresh in-memory engine."""
    from db import Base
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def session(test_engine):
    """Transactional session."""
    conn = test_engine.connect()
    trans = conn.begin()
    session = Session(bind=conn)
    yield session
    session.close()
    trans.rollback()
    conn.close()


def test_compute_board_time_minutes_normal():
    """Test time-to-minutes conversion for normal case."""
    from features import compute_board_time_minutes
    assert compute_board_time_minutes("09:30:00") == 0
    assert compute_board_time_minutes("09:45:00") == 15
    assert compute_board_time_minutes("10:00:00") == 30
    assert compute_board_time_minutes("14:30:00") == 300


def test_compute_board_time_minutes_edge_cases():
    """Test edge cases for time conversion."""
    from features import compute_board_time_minutes
    assert compute_board_time_minutes(None) is None
    assert compute_board_time_minutes("") is None
    assert compute_board_time_minutes("invalid") is None


def test_compute_seal_strength():
    """Test seal strength computation."""
    from features import compute_seal_strength
    assert compute_seal_strength(5000, 100) == 50.0
    assert compute_seal_strength(None, 100) == 0.0
    assert compute_seal_strength(5000, 0) == 0.0
    assert compute_seal_strength(5000, None) == 0.0


def test_compute_features_empty(session, monkeypatch):
    """Verify empty result when no limit-up data exists."""
    from features import compute_features_for_date

    monkeypatch.setattr("features.get_session", lambda: session)

    df = compute_features_for_date(date(2025, 1, 3))
    assert df.empty


def test_compute_features_with_data(session, monkeypatch):
    """Verify features computed correctly from limit-up data."""
    from db import DailyLimitUp, DailySentiment
    from features import compute_features_for_date

    monkeypatch.setattr("features.get_session", lambda: session)

    # Insert previous day sentiment
    s = DailySentiment(
        trade_date=date(2025, 1, 2),
        limit_up_count=40,
        blink_rate=0.1,
    )
    session.add(s)

    # Insert limit-up data
    r = DailyLimitUp(
        trade_date=date(2025, 1, 3),
        stock_code="000001",
        stock_name="平安银行",
        limit_up_time="10:00:00",
        limit_up_rank=1,
        seal_amount=5000,
        turn_over=5.5,
        float_market_cap=100,
        amount=1000,
        open_price=10.5,
        close_price=11.0,
        high_price=11.0,
        low_price=10.3,
        pre_close=10.0,
    )
    session.add(r)
    session.flush()

    df = compute_features_for_date(date(2025, 1, 3))
    assert len(df) == 1
    row = df.iloc[0]
    assert row["stock_code"] == "000001"
    assert row["board_time_minutes"] == 30
    assert row["seal_strength"] == 50.0
    assert row["is_first_board"] == 1
    assert row["board_height"] == 1
    assert row["seal_strength"] is not None
    assert row["turnover_rate"] == 5.5
    assert row["gap_pct"] == 5.0
    assert row["day_range_pct"] == 7.0
    assert row["prev_limit_up_count"] == 40
    assert row["prev_blink_rate"] == 0.1
    # Label should be None (filled by label_builder)
    assert pd.isna(row["label"]) or row["label"] is None


def test_get_feature_columns():
    """Verify get_feature_columns returns expected list."""
    from features import get_feature_columns
    cols = get_feature_columns()
    assert isinstance(cols, list)
    assert len(cols) == 10
    assert "board_time_minutes" in cols
    assert "seal_strength" in cols
    assert "label" not in cols


def test_save_features(session, monkeypatch):
    """Verify features can be saved and retrieved."""
    from db import StockFeatures
    from features import save_features

    monkeypatch.setattr("features.get_session", lambda: session)

    df = pd.DataFrame([{
        "trade_date": date(2025, 1, 3),
        "stock_code": "000001",
        "stock_name": "平安银行",
        "board_time_minutes": 30,
        "seal_strength": 50.0,
        "is_first_board": 1,
        "board_height": 1,
        "is_leader_board": 1,
        "amount": 5000.0,
        "float_market_cap": 100.0,
        "turnover_rate": 5.5,
        "volume_ratio": None,
        "sector_strength": None,
        "gap_pct": 5.0,
        "day_range_pct": 7.0,
        "prev_limit_up_count": 40,
        "prev_blink_rate": 0.1,
        "prev_market_sent_idx": None,
        "label": None,
    }])

    count = save_features(df, date(2025, 1, 3))
    assert count == 1

    row = session.query(StockFeatures).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001"
    ).first()
    assert row is not None
    assert row.board_time_minutes == 30
    assert row.seal_strength == 50.0
