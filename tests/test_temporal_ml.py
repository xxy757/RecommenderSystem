"""XUE-17 M1/M2: 训练三段隔离与历史模型版本选择测试（仅临时样本与 mock 接口）。"""

from datetime import date, timedelta
import sys
import types

import numpy as np
import pandas as pd
import pytest

from app.models.orm import StockFeatures, ModelPrediction
import app.repository as repo_pkg
import app.utils as utils_pkg


def _codes():
    return [f"{i:06d}" for i in range(1, 11)]


def _seed_features(session, dates, codes=None):
    codes = codes or _codes()
    rows = []
    for day in dates:
        for idx, code in enumerate(codes):
            rows.append(
                StockFeatures(
                    trade_date=day,
                    stock_code=code,
                    stock_name=f"样本{code}",
                    board_time_minutes=5 + (idx * 10) % 240,
                    seal_strength=0.01 * (idx + 1),
                    is_first_board=1 if idx % 2 == 0 else 0,
                    board_height=1 + idx % 3,
                    turnover_rate=3.0 + idx,
                    prev_limit_up_count=30 + idx,
                    prev_blink_rate=0.1 + idx * 0.01,
                    # 故意写旧列，验证训练只读 label_source 的可用标签
                    label=0,
                )
            )
    session.add_all(rows)
    session.flush()
    return rows


@pytest.fixture
def lab_calendar(monkeypatch):
    state = {"labels": {}, "as_of": [], "next": {}}

    label_mod = types.ModuleType("app.repository.label_source")

    def resolve_labels(session, start_date, end_date, as_of):
        state["as_of"].append(as_of)
        return {
            key: value
            for key, value in state["labels"].items()
            if start_date <= key[0] <= end_date and value is not None
        }

    label_mod.resolve_labels = resolve_labels
    cal_mod = types.ModuleType("app.utils.market_calendar")

    def next_session(day):
        return state["next"].get(day)

    cal_mod.next_session = next_session
    monkeypatch.setitem(sys.modules, "app.repository.label_source", label_mod)
    monkeypatch.setitem(sys.modules, "app.utils.market_calendar", cal_mod)
    monkeypatch.setattr(repo_pkg, "label_source", label_mod, raising=False)
    monkeypatch.setattr(utils_pkg, "market_calendar", cal_mod, raising=False)
    return state


def _day_labels(dates, codes=None, invert_dates=()):
    codes = codes or _codes()
    labels = {}
    for day in dates:
        for idx, code in enumerate(codes):
            value = 1 if idx < 3 else 0
            if day in invert_dates:
                value = 1 - value
            labels[(day, code)] = value
    return labels


# ---------------------------------------------------------------------------
# M1: 标签加载与三段训练
# ---------------------------------------------------------------------------

def test_load_training_data_only_uses_resolved_labels_as_of(session, fake_scope, monkeypatch, lab_calendar):
    import app.ml.trainer as trainer

    monkeypatch.setattr(trainer, "session_scope", fake_scope)
    d1, d2 = date(2026, 4, 1), date(2026, 4, 2)
    _seed_features(session, [d1, d2], codes=["000001", "000002"])
    lab_calendar["labels"] = {(d1, "000001"): 1, (d1, "000002"): None}

    X, y, trade_dates = trainer.load_training_data(
        d1, d2, return_dates=True, as_of=d2
    )

    assert lab_calendar["as_of"] == [d2]
    assert len(X) == 1
    assert y.tolist() == [1]
    assert trade_dates.tolist() == [d1]


def test_rolling_train_three_segments_purges_boundaries_and_isolates_holdout(
    session, fake_scope, monkeypatch, tmp_path, lab_calendar
):
    import app.ml.trainer as trainer

    dates = [date(2026, 4, 1) + timedelta(days=i) for i in range(30)]
    test_date = date(2026, 5, 1)
    _seed_features(session, dates)
    lab_calendar["labels"] = _day_labels(dates)
    lab_calendar["next"] = {d: d + timedelta(days=1) for d in dates}

    monkeypatch.setattr(trainer, "session_scope", fake_scope)
    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)

    calls = {}
    orig_train = trainer.train_model

    def wrapped_train(X_train, y_train, X_val, y_val):
        calls["train"] = (X_train.copy(), y_train.copy())
        calls["early"] = (X_val.copy(), y_val.copy())
        return orig_train(X_train, y_train, X_val, y_val)

    orig_eval = trainer.evaluate_model

    def wrapped_eval(model, X_test, y_test, trade_dates=None):
        calls["eval_rows"] = len(X_test)
        calls["eval_dates"] = sorted(set(trade_dates))
        return orig_eval(model, X_test, y_test, trade_dates=trade_dates)

    monkeypatch.setattr(trainer, "train_model", wrapped_train)
    monkeypatch.setattr(trainer, "evaluate_model", wrapped_eval)

    result = trainer.run_rolling_train(test_date)

    assert result["status"] == "evaluated"
    seg = result["segments"]
    # 30 个交易日 -> 21/3/6；训练尾日与早停尾日各因目标日触及下一段被整日剔除
    assert seg["train"] == {
        "start": "2026-04-01", "end": "2026-04-20", "days": 20,
        "rows": 200, "purged_rows": 10,
    }
    assert seg["early_stop"] == {
        "start": "2026-04-22", "end": "2026-04-23", "days": 2,
        "rows": 20, "purged_rows": 10,
    }
    assert seg["holdout"] == {
        "start": "2026-04-25", "end": "2026-04-30", "days": 6,
        "rows": 60, "purged_rows": 0,
    }
    assert len(calls["train"][0]) == 200
    assert len(calls["early"][0]) == 20
    assert calls["eval_rows"] == 60
    assert calls["eval_dates"] == dates[24:]
    assert result["n_samples"] == 60
    assert result["early_stopping_used"] is True
    assert result["holdout_used_for_early_stopping"] is False
    assert result["version"] == "20260501"
    assert lab_calendar["as_of"] == [test_date]
    assert (tmp_path / "model_20260501.pkl").exists()

    first_train = calls["train"]
    first_early = calls["early"]

    # 只改留出段标签，训练段/早停段输入必须完全一致（不能影响训练或早停）
    holdout_dates = set(dates[24:])
    lab_calendar["labels"].update(_day_labels(dates, invert_dates=holdout_dates))
    trainer.run_rolling_train(test_date)

    pd.testing.assert_frame_equal(calls["train"][0], first_train[0])
    pd.testing.assert_series_equal(calls["train"][1], first_train[1])
    pd.testing.assert_frame_equal(calls["early"][0], first_early[0])
    pd.testing.assert_series_equal(calls["early"][1], first_early[1])


def test_rolling_train_skips_explicitly_for_few_days_and_class_shortage(
    session, fake_scope, monkeypatch, tmp_path, lab_calendar
):
    import app.ml.trainer as trainer

    monkeypatch.setattr(trainer, "session_scope", fake_scope)
    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)

    few_dates = [date(2026, 4, 1), date(2026, 4, 2)]
    _seed_features(session, few_dates)
    lab_calendar["labels"] = _day_labels(few_dates)
    lab_calendar["next"] = {d: d + timedelta(days=1) for d in few_dates}

    res = trainer.run_rolling_train(date(2026, 5, 1))
    assert res["status"] == "skipped"
    assert res["reason"] == "insufficient_trading_days"
    assert list(tmp_path.glob("model_*.pkl")) == []


def test_rolling_train_holdout_single_class_still_trains_and_marks_auc_unavailable(
    session, fake_scope, monkeypatch, tmp_path, lab_calendar
):
    import math
    import app.ml.trainer as trainer

    dates = [date(2026, 4, 1) + timedelta(days=i) for i in range(30)]
    _seed_features(session, dates)
    base_labels = _day_labels(dates)
    lab_calendar["labels"] = dict(base_labels)
    lab_calendar["next"] = {d: d + timedelta(days=1) for d in dates}

    monkeypatch.setattr(trainer, "session_scope", fake_scope)
    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)

    calls = []
    orig_train = trainer.train_model

    def wrapped_train(X_train, y_train, X_val, y_val):
        calls.append((X_train.copy(), y_train.copy(), X_val.copy(), y_val.copy()))
        return orig_train(X_train, y_train, X_val, y_val)

    monkeypatch.setattr(trainer, "train_model", wrapped_train)

    ok = trainer.run_rolling_train(date(2026, 5, 1))
    assert ok["status"] == "evaluated"
    assert ok["auc_available"] is True

    # 留出段改为单类：训练与早停输入必须完全一致，模型仍保存，AUC 标不可用
    holdout_dates = set(dates[24:])
    labels = dict(base_labels)
    for day in holdout_dates:
        for code in _codes():
            labels[(day, code)] = 0
    lab_calendar["labels"] = labels

    res = trainer.run_rolling_train(date(2026, 5, 1))
    assert res["status"] == "evaluated"
    assert res["auc"] is None
    assert res["auc_available"] is False
    assert res["evaluation_status"] == "auc_unavailable_single_class"
    assert (tmp_path / "model_20260501.pkl").exists()

    pd.testing.assert_frame_equal(calls[0][0], calls[1][0])
    pd.testing.assert_series_equal(calls[0][1], calls[1][1])
    pd.testing.assert_frame_equal(calls[0][2], calls[1][2])
    pd.testing.assert_series_equal(calls[0][3], calls[1][3])


def test_train_service_formats_unavailable_auc_without_error(monkeypatch):
    import math
    from app.services.train_service import TrainService

    captured = {}

    def fake_run(d):
        return {
            "status": "evaluated",
            "reason": None,
            "version": "20260501",
            "auc": None,
            "auc_available": False,
            "evaluation_status": "auc_unavailable_single_class",
            "precision": 0.1,
            "precision_at_3": 0.0,
            "precision_at_5": 0.0,
            "n_samples": 2,
            "best_iteration": 1,
            "segments": {"train": {}, "early_stop": {}, "holdout": {}},
        }

    monkeypatch.setattr("app.services.train_service.run_rolling_train", fake_run)
    result = TrainService().train(date(2026, 5, 1))
    assert result is not None
    assert result["auc_available"] is False
    assert math.isnan(result["auc"])
    # 下游按 :.4f 格式化时不能抛错
    assert f"{result['auc']:.4f}" == "nan"


def test_rolling_train_skips_when_early_stop_single_class(
    session, fake_scope, monkeypatch, tmp_path, lab_calendar
):
    import app.ml.trainer as trainer

    dates = [date(2026, 4, 1) + timedelta(days=i) for i in range(30)]
    _seed_features(session, dates)
    labels = _day_labels(dates)
    for day in dates[21:24]:
        for code in _codes():
            labels[(day, code)] = 0
    lab_calendar["labels"] = labels
    lab_calendar["next"] = {d: d + timedelta(days=1) for d in dates}

    monkeypatch.setattr(trainer, "session_scope", fake_scope)
    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)

    res = trainer.run_rolling_train(date(2026, 5, 1))
    assert res["status"] == "skipped"
    assert res["reason"] == "class_insufficient_early_stop"
    assert list(tmp_path.glob("model_*.pkl")) == []


def test_rolling_train_skips_empty_early_stop_after_purge(
    session, fake_scope, monkeypatch, tmp_path, lab_calendar
):
    import app.ml.trainer as trainer

    # 4 个交易日 -> 2/1/1，早停仅 1 天，其标签目标日进入留出段，整日剔除后为空
    dates = [date(2026, 4, 1) + timedelta(days=i) for i in range(4)]
    _seed_features(session, dates)
    lab_calendar["labels"] = _day_labels(dates)
    lab_calendar["next"] = {d: d + timedelta(days=1) for d in dates}

    monkeypatch.setattr(trainer, "session_scope", fake_scope)
    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)

    res = trainer.run_rolling_train(date(2026, 5, 1))
    assert res["status"] == "skipped"
    assert res["reason"] == "empty_early_stop_samples"
    assert list(tmp_path.glob("model_*.pkl")) == []


def test_train_service_returns_none_for_skipped(monkeypatch):
    from app.services.train_service import TrainService

    monkeypatch.setattr(
        "app.services.train_service.run_rolling_train",
        lambda d: {"status": "skipped", "reason": "insufficient_trading_days"},
    )
    assert TrainService().train(date(2026, 5, 1)) is None


def test_split_temporal_segments_29_days_uses_cumulative_boundaries():
    import app.ml.trainer as trainer

    dates = [date(2026, 4, 1) + timedelta(days=i) for i in range(29)]
    segments = trainer.split_temporal_segments(pd.Series(dates))

    assert len(segments["train"]["dates"]) == 20
    assert len(segments["early_stop"]["dates"]) == 3
    assert len(segments["holdout"]["dates"]) == 6
    assert segments["train"]["start"] == dates[0]
    assert segments["train"]["end"] == dates[19]
    assert segments["early_stop"]["start"] == dates[20]
    assert segments["early_stop"]["end"] == dates[22]
    assert segments["holdout"]["start"] == dates[23]
    assert segments["holdout"]["end"] == dates[28]


# ---------------------------------------------------------------------------
# M2: 按截止日选择合法历史版本，不反序列化未来文件
# ---------------------------------------------------------------------------

def _small_model():
    import lightgbm as lgb

    rng = np.random.RandomState(7)
    X = rng.rand(30, 7)
    y = (X[:, 0] > 0.5).astype(int)
    return lgb.train(
        {"objective": "binary", "verbosity": -1, "min_data_in_leaf": 5},
        lgb.Dataset(X, label=y),
        num_boost_round=5,
    )


def test_predict_selects_latest_legal_version_not_after_trade_date(
    session, fake_scope, monkeypatch, tmp_path
):
    import app.ml.trainer as trainer
    import app.ml.predictor as predictor

    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)
    model = _small_model()
    trainer.save_model(model, "20260510")
    trainer.save_model(model, "20260515")
    # 未来版本与非法版本故意写入损坏内容：若被反序列化会立刻报错
    (tmp_path / "model_20260520.pkl").write_bytes(b"not a pickle")
    (tmp_path / "model_20261301.pkl").write_bytes(b"not a pickle")
    (tmp_path / "model_bad.pkl").write_bytes(b"not a pickle")

    monkeypatch.setattr(predictor, "session_scope", fake_scope)
    day = date(2026, 5, 15)
    _seed_features(session, [day, date(2026, 5, 14)], codes=["000001", "000002"])

    df, version = predictor.predict_for_date(day)
    assert version == "20260515"
    assert len(df) == 2

    _, past_version = predictor.predict_for_date(date(2026, 5, 14))
    assert past_version == "20260510"
    # 当日版本可用（<= trade_date）
    assert trainer.find_model_for_date(day).name == "model_20260515.pkl"


def test_predict_skips_when_only_future_or_invalid_models(
    session, fake_scope, monkeypatch, tmp_path
):
    import app.ml.trainer as trainer
    import app.ml.predictor as predictor

    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)
    (tmp_path / "model_20260520.pkl").write_bytes(b"not a pickle")
    (tmp_path / "model_bad.pkl").write_bytes(b"not a pickle")
    (tmp_path / "model_20261301.pkl").write_bytes(b"not a pickle")

    monkeypatch.setattr(predictor, "session_scope", fake_scope)
    day = date(2026, 5, 15)
    _seed_features(session, [day], codes=["000001"])
    df, version = predictor.predict_for_date(day)
    assert df.empty
    assert version is None


def test_predict_service_records_actual_version_and_skips_without_model(
    session, fake_scope, monkeypatch, tmp_path
):
    import app.ml.trainer as trainer
    import app.ml.predictor as predictor
    import app.services.predict_service as predict_service_mod

    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)
    model = _small_model()
    trainer.save_model(model, "20260510")
    trainer.save_model(model, "20260515")
    (tmp_path / "model_20260520.pkl").write_bytes(b"not a pickle")

    monkeypatch.setattr(predictor, "session_scope", fake_scope)
    monkeypatch.setattr(predict_service_mod, "session_scope", fake_scope)

    day = date(2026, 5, 15)
    _seed_features(session, [day], codes=["000001", "000002"])
    service = predict_service_mod.PredictService()

    assert service.predict_and_save(day) == 2
    rows = session.query(ModelPrediction).filter_by(trade_date=day).all()
    assert len(rows) == 2
    assert {r.model_version for r in rows} == {"20260515"}

    # 同日同码幂等：重复调用不增行
    assert service.predict_and_save(day) == 2
    assert session.query(ModelPrediction).filter_by(trade_date=day).count() == 2

    # 无模型版本时返回 0 且不写预测
    empty_dir = tmp_path / "empty_models"
    empty_dir.mkdir()
    monkeypatch.setattr(trainer, "MODEL_DIR", empty_dir)
    next_day = date(2026, 5, 16)
    _seed_features(session, [next_day], codes=["000003"])
    assert service.predict_and_save(next_day) == 0
    assert session.query(ModelPrediction).filter_by(trade_date=next_day).count() == 0
