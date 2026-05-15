"""predict_model.py 测试 —— 盘后预测。"""

import pytest
import pickle
from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.fixture(scope="module")
def test_engine():
    from db import Base
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def session(test_engine):
    conn = test_engine.connect()
    trans = conn.begin()
    session = Session(bind=conn)
    yield session
    session.close()
    trans.rollback()
    conn.close()


def _create_mock_model():
    """Create a trivial LightGBM model for testing."""
    import lightgbm as lgb
    import numpy as np

    # 10 features matching get_feature_columns():
    # board_time_minutes, seal_strength, is_first_board, board_height,
    # turnover_rate, gap_pct, day_range_pct,
    # prev_limit_up_count, prev_blink_rate, prev_market_sent_idx
    X = np.array([[10, 0.1, 1, 1, 5, 3, 5, 50, 0.1, 0.5],
                   [60, 0.3, 0, 2, 10, 2, 4, 40, 0.2, 0.3],
                   [30, 0.05, 1, 3, 8, 5, 7, 60, 0.05, 0.7]])
    y = np.array([1, 0, 1])

    train_data = lgb.Dataset(X, label=y)
    model = lgb.train(
        {"objective": "binary", "verbosity": -1},
        train_data,
        num_boost_round=10,
    )
    return model


def _seed_features(session):
    """Insert some stock features for prediction."""
    from db import StockFeatures

    f1 = StockFeatures(
        trade_date=date(2025, 1, 3),
        stock_code="000001",
        stock_name="平安银行",
        board_time_minutes=10,
        seal_strength=50.0,
        is_first_board=1,
        board_height=1,
        turnover_rate=5.5,
        gap_pct=5.0,
        day_range_pct=7.0,
        prev_limit_up_count=50,
        prev_blink_rate=0.1,
        prev_market_sent_idx=0.5,
    )
    f2 = StockFeatures(
        trade_date=date(2025, 1, 3),
        stock_code="000002",
        stock_name="万科A",
        board_time_minutes=60,
        seal_strength=10.0,
        is_first_board=0,
        board_height=2,
        turnover_rate=10.0,
        gap_pct=2.0,
        day_range_pct=4.0,
        prev_limit_up_count=50,
        prev_blink_rate=0.1,
        prev_market_sent_idx=0.3,
    )
    session.add_all([f1, f2])
    session.flush()


def test_predict_for_date(session, monkeypatch):
    """Verify prediction returns DataFrame with expected columns."""
    from predict_model import predict_for_date

    monkeypatch.setattr("predict_model.get_session", lambda: session)

    mock_model = _create_mock_model()

    def mock_load(path=None):
        return mock_model, "20250103"

    monkeypatch.setattr("predict_model.load_model", mock_load)

    _seed_features(session)

    df, actual_version = predict_for_date(date(2025, 1, 3), model=mock_model)
    assert len(df) == 2
    assert "stock_code" in df.columns
    assert "stock_name" in df.columns
    assert "limit_up_prob" in df.columns
    assert actual_version is None
    # Probabilities should be between 0 and 1
    assert all(0 <= p <= 1 for p in df["limit_up_prob"])


def test_predict_for_date_empty_features(session, monkeypatch):
    """Verify empty DataFrame when no features exist."""
    from predict_model import predict_for_date

    monkeypatch.setattr("predict_model.get_session", lambda: session)

    mock_model = _create_mock_model()
    df, actual_version = predict_for_date(date(2099, 12, 31), model=mock_model)
    assert df.empty
    assert actual_version is None


def test_predict_for_date_no_model(session, monkeypatch):
    """Verify empty DataFrame when no model is available."""
    from predict_model import predict_for_date

    monkeypatch.setattr("predict_model.get_session", lambda: session)

    def mock_load(path=None):
        return None, None

    monkeypatch.setattr("predict_model.load_model", mock_load)

    _seed_features(session)
    df, actual_version = predict_for_date(date(2025, 1, 3))
    assert df.empty
    assert actual_version is None


def test_save_predictions(session, monkeypatch):
    """Verify predictions are saved correctly."""
    from predict_model import save_predictions

    monkeypatch.setattr("predict_model.get_session", lambda: session)

    df = pd.DataFrame([
        {"stock_code": "000001", "stock_name": "平安银行", "limit_up_prob": 0.75},
        {"stock_code": "000002", "stock_name": "万科A", "limit_up_prob": 0.30},
    ])

    count = save_predictions(df, date(2025, 1, 3), model_version="v1")
    assert count == 2

    from db import ModelPrediction
    rows = session.query(ModelPrediction).filter_by(trade_date=date(2025, 1, 3)).all()
    assert len(rows) == 2
    probs = [r.limit_up_prob for r in rows]
    assert 0.75 in probs
    assert 0.30 in probs


def test_save_predictions_empty(session, monkeypatch):
    """Verify empty predictions return 0 without error."""
    from predict_model import save_predictions

    monkeypatch.setattr("predict_model.get_session", lambda: session)
    count = save_predictions(pd.DataFrame(), date(2025, 1, 3))
    assert count == 0
