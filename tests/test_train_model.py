"""train_model.py 测试 —— 滚动窗口 LightGBM 训练。"""

import pytest
import pickle
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from config import MODEL_DIR


@pytest.fixture(scope="module")
def test_engine():
    """Fresh in-memory engine."""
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


def _seed_features(session, n_samples=100):
    """Insert synthetic labeled features for training."""
    from db import StockFeatures
    from features import get_feature_columns
    np.random.seed(42)

    for i in range(n_samples):
        label = int(np.random.random() > 0.5)
        day = date(2025, 1, 1) + pd.Timedelta(days=i // 10)
        f = StockFeatures(
            trade_date=day,
            stock_code=f"{i:06d}",
            stock_name=f"stock_{i}",
            board_time_minutes=int(np.random.uniform(0, 240)),
            seal_strength=np.random.uniform(0, 100),
            is_first_board=int(np.random.random() > 0.3),
            board_height=int(np.random.randint(1, 5)),
            turnover_rate=np.random.uniform(1, 20),
            gap_pct=np.random.uniform(-5, 10),
            day_range_pct=np.random.uniform(1, 10),
            prev_limit_up_count=int(np.random.randint(20, 80)),
            prev_blink_rate=np.random.uniform(0, 0.3),
            label=label,
        )
        session.add(f)
    session.flush()


def test_load_training_data(session, monkeypatch):
    """Verify training data loads with correct shape."""
    from train_model import load_training_data

    monkeypatch.setattr("train_model.get_session", lambda: session)
    _seed_features(session, 100)

    X, y = load_training_data(date(2025, 1, 1), date(2025, 1, 31))
    assert len(X) > 0
    assert len(X) == len(y)
    assert set(y.unique()).issubset({0, 1})


def test_train_model(session, monkeypatch):
    """Verify model training produces a valid LightGBM Booster."""
    from train_model import load_training_data, train_model

    monkeypatch.setattr("train_model.get_session", lambda: session)
    _seed_features(session, 100)

    X, y = load_training_data(date(2025, 1, 1), date(2025, 1, 31))
    split_idx = int(len(X) * 0.8)
    X_train, X_val = X.iloc[:split_idx], X.iloc[split_idx:]
    y_train, y_val = y.iloc[:split_idx], y.iloc[split_idx:]

    model = train_model(X_train, y_train, X_val, y_val)
    assert model is not None


def test_train_model_insufficient_data():
    """Verify None returned when too few samples."""
    from train_model import train_model
    X = pd.DataFrame({"a": [1]})
    y = pd.Series([0])
    model = train_model(X, y, None, None)
    assert model is None


def test_evaluate_model(session, monkeypatch):
    """Verify metrics dict is returned."""
    from train_model import load_training_data, train_model, evaluate_model

    monkeypatch.setattr("train_model.get_session", lambda: session)
    _seed_features(session, 100)

    X, y = load_training_data(date(2025, 1, 1), date(2025, 1, 31))
    split_idx = int(len(X) * 0.8)
    X_train, X_val = X.iloc[:split_idx], X.iloc[split_idx:]
    y_train, y_val = y.iloc[:split_idx], y.iloc[split_idx:]

    model = train_model(X_train, y_train, X_val, y_val)
    metrics = evaluate_model(model, X_val, y_val)

    assert "auc" in metrics
    assert "accuracy" in metrics
    assert metrics["n_samples"] > 0


def test_save_and_load_model(session, monkeypatch, tmp_path):
    """Verify model pickle save and load roundtrip."""
    from train_model import (
        load_training_data, train_model, save_model, load_model,
    )

    monkeypatch.setattr("train_model.get_session", lambda: session)
    # Override MODEL_DIR for test
    monkeypatch.setattr("train_model.MODEL_DIR", tmp_path)
    monkeypatch.setattr("config.MODEL_DIR", tmp_path)
    _seed_features(session, 100)

    X, y = load_training_data(date(2025, 1, 1), date(2025, 1, 31))
    split_idx = int(len(X) * 0.8)
    X_train, X_val = X.iloc[:split_idx], X.iloc[split_idx:]
    y_train, y_val = y.iloc[:split_idx], y.iloc[split_idx:]

    model = train_model(X_train, y_train, X_val, y_val)
    path = save_model(model, "20250115")

    loaded, version = load_model(path)
    assert loaded is not None
    assert version == "20250115"

    # Predict should give same results
    preds_orig = model.predict(X_val[:5])
    preds_loaded = loaded.predict(X_val[:5])
    np.testing.assert_array_almost_equal(preds_orig, preds_loaded)
