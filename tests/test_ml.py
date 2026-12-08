"""app/ml/trainer.py + app/ml/predictor.py 测试（对应旧 test_train_model.py / test_predict_model.py）。"""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.ml.features import get_feature_columns
from app.ml.trainer import (
    train_model, evaluate_model, save_model, load_model, split_by_trade_date,
)
from app.models.orm import StockFeatures


# ---------------------------------------------------------------------------
# 训练
# ---------------------------------------------------------------------------

def _make_xy(n=100, seed=42):
    """构造合成训练数据：特征值与标签弱相关，保证可学习。"""
    rng = np.random.RandomState(seed)
    cols = get_feature_columns()
    X = pd.DataFrame(rng.rand(n, len(cols)) * [240, 1, 1, 5, 20, 80, 0.3], columns=cols)
    # 标签与封板时间负相关（封板越早越可能连板）
    y = pd.Series((X["board_time_minutes"] < 120).astype(int))
    return X, y


def test_train_model_returns_booster():
    """验证正常数据训练出 LightGBM Booster。"""
    X, y = _make_xy()
    split = int(len(X) * 0.8)
    model = train_model(X.iloc[:split], y.iloc[:split], X.iloc[split:], y.iloc[split:])
    assert model is not None


def test_train_model_insufficient_data():
    """验证样本数低于 MIN_TRAIN_SAMPLES 时返回 None。"""
    X = pd.DataFrame({"a": [1]})
    y = pd.Series([0])
    assert train_model(X, y, None, None) is None


def test_train_model_empty():
    """验证空数据返回 None。"""
    assert train_model(pd.DataFrame(), pd.Series(dtype=int), None, None) is None


def test_evaluate_model():
    """验证评估指标字典包含关键字段。"""
    X, y = _make_xy()
    split = int(len(X) * 0.8)
    X_train, X_val = X.iloc[:split], X.iloc[split:]
    y_train, y_val = y.iloc[:split], y.iloc[split:]

    model = train_model(X_train, y_train, X_val, y_val)
    metrics = evaluate_model(model, X_val, y_val)

    assert "auc" in metrics
    assert "accuracy" in metrics
    assert "precision" in metrics
    assert "precision_at_3" in metrics
    assert "precision_at_5" in metrics
    assert 0.0 <= metrics["precision_at_3"] <= 1.0
    assert 0.0 <= metrics["precision_at_5"] <= 1.0
    assert metrics["n_samples"] > 0


def test_split_by_trade_date_no_cross_day_leakage():
    """验证按交易日边界切分时，同一交易日的所有样本不会同时落入训练集和验证集。"""
    X, y = _make_xy(50)
    # 构造 5 个交易日，每天 10 条样本
    dates = pd.Series([date(2026, 5, d) for d in [1, 2, 3, 4, 5] for _ in range(10)])

    X_train, y_train, X_val, y_val, val_dates = split_by_trade_date(X, y, dates, train_ratio=0.8)

    assert len(X_train) == 40
    assert len(X_val) == 10
    assert set(val_dates.unique()) == {date(2026, 5, 5)}

    model = train_model(X_train, y_train, X_val, y_val)
    metrics = evaluate_model(model, X_val, y_val, trade_dates=val_dates)
    assert "precision_at_3" in metrics
    assert "precision_at_5" in metrics


def test_evaluate_model_empty():
    """验证空测试集返回空字典。"""
    assert evaluate_model(None, pd.DataFrame(), pd.Series(dtype=int)) == {}


# ---------------------------------------------------------------------------
# 持久化
# ---------------------------------------------------------------------------

def test_save_and_load_model_roundtrip(tmp_path, monkeypatch):
    """验证模型保存/加载往返一致性，且版本号取自文件名。"""
    import app.ml.trainer as trainer

    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)

    X, y = _make_xy(40)
    model = train_model(X.iloc[:32], y.iloc[:32], None, None)
    path = save_model(model, "20250115")

    loaded, version = load_model(path)
    assert loaded is not None
    assert version == "20250115"

    preds_orig = model.predict(X.iloc[32:37])
    preds_loaded = loaded.predict(X.iloc[32:37])
    np.testing.assert_array_almost_equal(preds_orig, preds_loaded)

    assert (tmp_path / "importance_20250115.csv").exists()


def test_load_model_latest(tmp_path, monkeypatch):
    """验证不指定路径时加载最新版本的模型。"""
    import app.ml.trainer as trainer

    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)
    X, y = _make_xy(40)
    model = train_model(X.iloc[:32], y.iloc[:32], None, None)

    save_model(model, "20250101")
    save_model(model, "20250115")

    _, version = load_model()
    assert version == "20250115"


def test_load_model_missing(tmp_path, monkeypatch):
    """验证无模型文件时返回 (None, None)。"""
    import app.ml.trainer as trainer
    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)
    assert load_model() == (None, None)


# ---------------------------------------------------------------------------
# 预测
# ---------------------------------------------------------------------------

def _create_mock_model():
    """用 3 行真实数据训练一个小型 LightGBM 模型。"""
    import lightgbm as lgb

    X = np.array([
        [10, 0.1, 1, 1, 5, 50, 0.1],
        [60, 0.3, 0, 2, 10, 40, 0.2],
        [30, 0.05, 1, 3, 8, 60, 0.05],
    ])
    y = np.array([1, 0, 1])
    return lgb.train({"objective": "binary", "verbosity": -1}, lgb.Dataset(X, label=y), num_boost_round=10)


def _seed_features(session):
    """插入两只测试特征。"""
    session.add_all([
        StockFeatures(
            trade_date=date(2025, 1, 3), stock_code="000001", stock_name="平安银行",
            board_time_minutes=10, seal_strength=50.0, is_first_board=1, board_height=1,
            turnover_rate=5.5, gap_pct=5.0, day_range_pct=7.0,
            prev_limit_up_count=50, prev_blink_rate=0.1, prev_market_sent_idx=0.5,
        ),
        StockFeatures(
            trade_date=date(2025, 1, 3), stock_code="000002", stock_name="万科A",
            board_time_minutes=60, seal_strength=10.0, is_first_board=0, board_height=2,
            turnover_rate=10.0, gap_pct=2.0, day_range_pct=4.0,
            prev_limit_up_count=50, prev_blink_rate=0.1, prev_market_sent_idx=0.3,
        ),
    ])
    session.flush()


def test_predict_for_date(session, fake_scope, monkeypatch):
    """验证预测返回按概率降序的 DataFrame，传入模型时版本为 None。"""
    from datetime import date
    from app.ml.predictor import predict_for_date

    monkeypatch.setattr("app.ml.predictor.session_scope", fake_scope)
    _seed_features(session)

    mock_model = _create_mock_model()
    df, version = predict_for_date(date(2025, 1, 3), model=mock_model)

    assert len(df) == 2
    assert set(["stock_code", "stock_name", "limit_up_prob"]).issubset(df.columns)
    assert version is None
    assert all(0 <= p <= 1 for p in df["limit_up_prob"])
    assert df["limit_up_prob"].is_monotonic_decreasing  # 降序排列


def test_predict_for_date_empty_features(session, fake_scope, monkeypatch):
    """验证无特征数据时返回空 DataFrame。"""
    from datetime import date
    from app.ml.predictor import predict_for_date

    monkeypatch.setattr("app.ml.predictor.session_scope", fake_scope)
    df, _ = predict_for_date(date(2099, 12, 31), model=_create_mock_model())
    assert df.empty


def test_predict_for_date_no_model(session, fake_scope, monkeypatch):
    """验证无可用模型时返回空 DataFrame 和 None 版本。"""
    from datetime import date
    import app.ml.predictor as predictor
    from app.ml.predictor import predict_for_date

    monkeypatch.setattr(predictor, "session_scope", fake_scope)
    monkeypatch.setattr(predictor, "load_model", lambda path=None: (None, None))

    _seed_features(session)
    df, version = predict_for_date(date(2025, 1, 3))
    assert df.empty
    assert version is None


# ---------------------------------------------------------------------------
# 全空特征列（回归：akshare 新数据字段缺失导致 dtype=object，LightGBM 拒收）
# ---------------------------------------------------------------------------

_ALL_NONE_COLS = ["board_time_minutes", "seal_strength", "prev_limit_up_count", "prev_blink_rate"]


def test_train_model_with_all_null_feature_columns():
    """特征列整列为 NULL 时训练不应崩溃（回归：pandas dtypes must be int, float or bool）。"""
    X, y = _make_xy(40)
    for c in _ALL_NONE_COLS:
        X[c] = None
    split = int(len(X) * 0.8)
    model = train_model(X.iloc[:split], y.iloc[:split], X.iloc[split:], y.iloc[split:])
    assert model is not None


def test_predict_for_date_with_all_null_features(session, fake_scope, monkeypatch):
    """DB 特征全为 NULL 时预测不应崩溃，正常返回概率。"""
    from datetime import date
    from app.ml.predictor import predict_for_date

    monkeypatch.setattr("app.ml.predictor.session_scope", fake_scope)
    session.add_all([
        StockFeatures(
            trade_date=date(2025, 1, 4), stock_code="300001", stock_name="无特征甲",
            board_time_minutes=None, seal_strength=None, is_first_board=None,
            board_height=None, turnover_rate=None, gap_pct=None, day_range_pct=None,
            prev_limit_up_count=None, prev_blink_rate=None, prev_market_sent_idx=None,
        ),
        StockFeatures(
            trade_date=date(2025, 1, 4), stock_code="300002", stock_name="无特征乙",
            board_time_minutes=None, seal_strength=None, is_first_board=None,
            board_height=None, turnover_rate=None, gap_pct=None, day_range_pct=None,
            prev_limit_up_count=None, prev_blink_rate=None, prev_market_sent_idx=None,
        ),
    ])
    session.flush()

    df, _ = predict_for_date(date(2025, 1, 4), model=_create_mock_model())
    assert len(df) == 2
    assert all(0 <= p <= 1 for p in df["limit_up_prob"])
