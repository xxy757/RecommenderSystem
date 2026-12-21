"""XUE-19 (F-5/F-3): 可成交性硬过滤与无泄漏概率校准测试。"""

from datetime import date, timedelta
import sys
import types

import numpy as np
import pandas as pd
import pytest

from app.models.orm import (
    DailyLimitUp,
    ModelPrediction,
    Recommendation,
    StockFeatures,
)
from app.ml.calibrator import (
    ProbabilityCalibrator,
    compute_calibration_metrics,
    fit_calibrator,
)
from app.services.tradability_filter import (
    TradabilityConfig,
    evaluate_tradability,
    filter_tradable_candidates,
)


# ---------------------------------------------------------------------------
# F-5: 可成交性硬过滤与评级
# ---------------------------------------------------------------------------

def _feature(**kwargs):
    defaults = dict(
        stock_code="000001",
        board_time_minutes=30,
        seal_strength=0.03,
        turnover_rate=5.5,
        day_range_pct=4.0,
    )
    defaults.update(kwargs)
    return types.SimpleNamespace(**defaults)


def _limit_up(**kwargs):
    defaults = dict(
        stock_code="000001",
        open_price=None,
        high_price=None,
        low_price=None,
        close_price=None,
        seal_amount=None,
        float_market_cap=None,
        turn_over=None,
    )
    defaults.update(kwargs)
    return types.SimpleNamespace(**defaults)


def test_one_word_limit_up_ohlc_hard_rejected():
    """OHLC 四价相等且 >0 的全天一字板必须硬剔除。"""
    lu = _limit_up(
        open_price=11.0, high_price=11.0, low_price=11.0, close_price=11.0
    )
    res = evaluate_tradability(feature=_feature(turnover_rate=0.5), limit_up=lu)
    assert res.tradable is False
    assert res.rating == "untradable"
    assert res.rating_label == "不可买"
    assert res.is_one_word is True
    assert "full_day_one_word_limit_up" in res.reject_reasons


def test_one_word_limit_up_feature_proxy_hard_rejected():
    """无 OHLC 时，封板 0 分钟 + 振幅 <=0.1 + 低换手的特征代理判定一字板。"""
    res = evaluate_tradability(
        feature=_feature(
            board_time_minutes=0,
            day_range_pct=0.05,
            turnover_rate=1.0,
            seal_strength=0.01,
        ),
        limit_up=None,
    )
    assert res.tradable is False
    assert res.rating == "untradable"
    assert res.is_one_word is True
    assert "full_day_one_word_limit_up" in res.reject_reasons


def test_excessive_seal_to_float_ratio_hard_rejected():
    """封单/流通市值 >= max_seal_ratio 必须硬剔除（支持从 limit_up 计算）。"""
    lu = _limit_up(seal_amount=10.0, float_market_cap=100.0)  # 0.10 >= 0.08
    res = evaluate_tradability(feature=None, limit_up=lu)
    assert res.tradable is False
    assert res.rating == "untradable"
    assert abs(res.seal_ratio - 0.10) < 1e-9
    assert "excessive_seal_to_float_ratio" in res.reject_reasons


def test_high_turnover_quick_seal_board_retained_as_high():
    """高换手秒板（board_time=0 但换手 5.5%）不是一字板，必须保留并评 high。"""
    res = evaluate_tradability(
        feature=_feature(
            board_time_minutes=0,
            seal_strength=0.03,
            turnover_rate=5.5,
            day_range_pct=None,
        ),
        limit_up=_limit_up(),
    )
    assert res.tradable is True
    assert res.rating == "high"
    assert res.rating_label == "高(换手充分)"
    assert res.reject_reasons == []
    assert res.is_one_word is False


def test_medium_and_low_ratings():
    """可买标的按换手/振幅/封单比区分 medium 与 low。"""
    medium = evaluate_tradability(
        feature=_feature(turnover_rate=3.0, seal_strength=0.02, day_range_pct=1.5)
    )
    assert medium.tradable is True
    assert medium.rating == "medium"
    assert medium.rating_label == "中(一般可买)"

    low_by_turnover = evaluate_tradability(
        feature=_feature(turnover_rate=1.5, seal_strength=0.02, day_range_pct=1.0)
    )
    assert low_by_turnover.tradable is True
    assert low_by_turnover.rating == "low"
    assert low_by_turnover.rating_label == "低(偏紧缩量)"

    low_by_seal = evaluate_tradability(
        feature=_feature(turnover_rate=3.0, seal_strength=0.065, day_range_pct=1.0)
    )
    assert low_by_seal.tradable is True
    assert low_by_seal.rating == "low"

    high_by_range = evaluate_tradability(
        feature=_feature(turnover_rate=3.0, seal_strength=0.02, day_range_pct=3.5)
    )
    assert high_by_range.tradable is True
    assert high_by_range.rating == "high"


def test_tradability_config_env_override(monkeypatch):
    """阈值应支持环境变量覆盖。"""
    monkeypatch.setenv("TRADABILITY_MAX_SEAL_RATIO", "0.2")
    cfg = TradabilityConfig.from_env()
    assert cfg.max_seal_ratio == 0.2

    lu = _limit_up(seal_amount=10.0, float_market_cap=100.0)
    res = evaluate_tradability(feature=None, limit_up=lu, config=cfg)
    assert res.tradable is True


def test_filter_tradable_candidates_returns_accepted_and_rejected():
    """候选池过滤应分离可买/不可买并遵守 top_n 上限。"""
    preds = [
        types.SimpleNamespace(stock_code="000001", limit_up_prob=0.9),
        types.SimpleNamespace(stock_code="000002", limit_up_prob=0.8),
        types.SimpleNamespace(stock_code="000003", limit_up_prob=0.7),
        types.SimpleNamespace(stock_code="000004", limit_up_prob=0.6),
    ]
    features_map = {
        "000001": _feature(stock_code="000001", board_time_minutes=0, day_range_pct=0.0, turnover_rate=0.5),
        "000002": _feature(stock_code="000002", turnover_rate=6.0, seal_strength=0.02),
        "000003": _feature(stock_code="000003", turnover_rate=3.0, seal_strength=0.02),
        "000004": _feature(stock_code="000004", turnover_rate=8.0, seal_strength=0.02),
    }
    accepted, rejected = filter_tradable_candidates(
        preds, features_map, {}, top_n=2
    )
    assert [p.stock_code for p, _ in accepted] == ["000002", "000003"]
    assert [p.stock_code for p, _ in rejected] == ["000001"]
    assert len(accepted) <= 2


def test_candidates_text_excludes_untradable_and_annotates_rating(session, fake_scope, monkeypatch):
    """LLM 候选文本应剔除一字板、保留换手板并标注可成交性评级。"""
    from app.services.llm_service import LLMService

    monkeypatch.setattr("app.services.llm_service.session_scope", fake_scope)
    d = date(2025, 1, 3)

    from app.repository.prediction_repo import PredictionRepository

    PredictionRepository(session).save_predictions(
        [
            {"stock_code": "000001", "stock_name": "一字板", "limit_up_prob": 0.92},
            {"stock_code": "000002", "stock_name": "换手板", "limit_up_prob": 0.71},
        ],
        d,
    )
    session.add_all([
        StockFeatures(
            trade_date=d, stock_code="000001", stock_name="一字板",
            board_time_minutes=0, seal_strength=0.01, is_first_board=1,
            board_height=1, turnover_rate=0.5, day_range_pct=0.0,
        ),
        StockFeatures(
            trade_date=d, stock_code="000002", stock_name="换手板",
            board_time_minutes=0, seal_strength=0.03, is_first_board=1,
            board_height=1, turnover_rate=5.5, day_range_pct=None,
        ),
        DailyLimitUp(
            trade_date=d, stock_code="000001", stock_name="一字板", sector="银行",
            open_price=11.0, high_price=11.0, low_price=11.0, close_price=11.0,
        ),
        DailyLimitUp(
            trade_date=d, stock_code="000002", stock_name="换手板", sector="银行",
        ),
    ])
    session.flush()

    text = LLMService()._get_candidates_text(d, 20)
    assert "000001" not in text
    assert "000002" in text
    assert "已硬过滤 1 只一字板/超高封单不可买标的" in text
    assert "[可成交性: 高(换手充分)]" in text
    assert "板块: 银行(2家涨停)" in text


def test_recommend_drops_hallucinated_rejected_codes(session, fake_scope, monkeypatch):
    """LLM 若幻觉返回被硬剔除的代码，recommend 必须拦截且不写入推荐表。"""
    from app.services.llm_service import LLMService
    from app.repository.prediction_repo import PredictionRepository

    monkeypatch.setattr("app.services.llm_service.session_scope", fake_scope)
    monkeypatch.setattr("app.services.llm_service.is_llm_available", lambda: True)
    d = date(2025, 1, 3)

    PredictionRepository(session).save_predictions(
        [
            {"stock_code": "000001", "stock_name": "一字板", "limit_up_prob": 0.92},
            {"stock_code": "000002", "stock_name": "换手板", "limit_up_prob": 0.71},
        ],
        d,
    )
    session.add_all([
        StockFeatures(
            trade_date=d, stock_code="000001", stock_name="一字板",
            board_time_minutes=0, seal_strength=0.01, is_first_board=1,
            board_height=1, turnover_rate=0.5, day_range_pct=0.0,
        ),
        StockFeatures(
            trade_date=d, stock_code="000002", stock_name="换手板",
            board_time_minutes=0, seal_strength=0.03, is_first_board=1,
            board_height=1, turnover_rate=5.5, day_range_pct=None,
        ),
        DailyLimitUp(
            trade_date=d, stock_code="000001", stock_name="一字板", sector="银行",
            open_price=11.0, high_price=11.0, low_price=11.0, close_price=11.0,
        ),
        DailyLimitUp(
            trade_date=d, stock_code="000002", stock_name="换手板", sector="银行",
        ),
    ])
    session.flush()

    response = (
        '[{"stock_code": "000001", "stock_name": "一字板", "rank": 1, '
        '"reason": "hard", "risk": "none"}, '
        '{"stock_code": "000002", "stock_name": "换手板", "rank": 2, '
        '"reason": "good", "risk": "low"}]'
    )
    monkeypatch.setattr(
        "app.services.llm_service.call_deepseek", lambda prompt: response
    )

    items = LLMService().recommend(d, top_n=20)
    assert [it["stock_code"] for it in items] == ["000002"]
    saved = session.query(Recommendation).filter_by(trade_date=d).all()
    assert [r.stock_code for r in saved] == ["000002"]


# ---------------------------------------------------------------------------
# F-3: 无泄漏概率校准
# ---------------------------------------------------------------------------

def _biased_synthetic_scores(seed=7, n=4000, bias=1.5):
    """模拟 scale_pos_weight 造成的系统性偏高原始概率。"""
    rng = np.random.RandomState(seed)
    p_true = np.clip(rng.beta(1.5, 4.0, size=n) * 0.6 + 0.05, 0.02, 0.9)
    y = (rng.rand(n) < p_true).astype(int)
    logits = np.log(p_true / (1.0 - p_true)) + bias
    raw = 1.0 / (1.0 + np.exp(-logits))
    return raw, y


@pytest.mark.parametrize("method", ["platt", "isotonic"])
def test_calibration_improves_holdout_brier_and_slope(method):
    """Platt / Isotonic 在独立 holdout 上应改善 Brier 且校准斜率接近 1。"""
    raw, y = _biased_synthetic_scores()
    early = slice(0, 2000)
    holdout = slice(2000, 4000)

    calibrator = fit_calibrator(raw[early], y[early], method=method)
    assert calibrator.method == method
    assert calibrator.is_fitted

    holdout_probs = calibrator.transform(raw[holdout])
    assert np.all(holdout_probs >= 0.0)
    assert np.all(holdout_probs <= 1.0)

    calibrated = compute_calibration_metrics(y[holdout], holdout_probs)
    raw_metrics = compute_calibration_metrics(y[holdout], raw[holdout])

    assert calibrated["brier_score"] < raw_metrics["brier_score"]
    assert calibrated["calibration_slope"] is not None
    assert 0.6 <= calibrated["calibration_slope"] <= 1.5
    assert calibrated["ece"] < raw_metrics["ece"]


def test_fit_calibrator_degrades_gracefully():
    """单类别/样本不足/off 应降级为 uncalibrated 直通且输出仍在 [0,1]。"""
    assert fit_calibrator([0.1] * 5, [0, 1, 0, 1, 0], method="platt").method == "uncalibrated"
    assert fit_calibrator([0.1, 0.2, 0.3, 0.4, 0.5, 0.6], [1] * 6, method="platt").method == "uncalibrated"
    cal = fit_calibrator([0.5] * 10, [0, 1] * 5, method="off")
    assert cal.method == "uncalibrated"
    out = cal.transform(np.array([-0.2, 0.4, 1.2]))
    assert np.all(out >= 0.0) and np.all(out <= 1.0)
    assert out[1] == pytest.approx(0.4)


def test_evaluate_model_reports_holdout_calibration_metrics():
    """evaluate_model 应保留既有指标并输出校准前后 Brier/ECE/斜率。"""
    from app.ml.trainer import evaluate_model

    raw, y = _biased_synthetic_scores()
    early = slice(0, 2000)
    holdout = slice(2000, 4000)
    calibrator = fit_calibrator(raw[early], y[early], method="platt")

    class _StubModel:
        def predict(self, X):
            return raw[holdout]

    X_holdout = pd.DataFrame({"f": np.zeros(2000)})
    y_holdout = pd.Series(y[holdout])

    metrics = evaluate_model(
        _StubModel(), X_holdout, y_holdout, calibrator=calibrator
    )

    for key in (
        "auc", "accuracy", "precision", "recall",
        "precision_at_3", "precision_at_5", "n_samples",
    ):
        assert key in metrics
    assert metrics["calibration_method"] == "platt"
    assert metrics["brier_score"] < metrics["raw_brier_score"]
    assert abs(metrics["brier_score"] - compute_calibration_metrics(y[holdout], calibrator.transform(raw[holdout]))["brier_score"]) < 1e-9
    assert 0.6 <= metrics["calibration_slope"] <= 1.5
    assert metrics["ece"] is not None
    assert metrics["calibration_intercept"] is not None


# ---------------------------------------------------------------------------
# F-3: run_rolling_train 早停段拟合隔离
# ---------------------------------------------------------------------------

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
                    label=0,
                )
            )
    session.add_all(rows)
    session.flush()
    return rows


@pytest.fixture
def lab_calendar(monkeypatch):
    state = {"labels": {}, "next": {}}

    label_mod = types.ModuleType("app.repository.label_source")

    def resolve_labels(session, start_date, end_date, as_of):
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
    monkeypatch.setattr("app.repository.label_source", label_mod, raising=False)
    monkeypatch.setattr("app.utils.market_calendar", cal_mod, raising=False)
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


def test_rolling_train_fits_calibrator_only_on_early_stop(
    session, fake_scope, monkeypatch, tmp_path, lab_calendar
):
    """校准器必须严格只在 early_stop 段拟合，holdout 标签变化不得影响拟合输入。"""
    import app.ml.trainer as trainer

    dates = [date(2026, 4, 1) + timedelta(days=i) for i in range(30)]
    test_date = date(2026, 5, 1)
    _seed_features(session, dates)
    lab_calendar["labels"] = _day_labels(dates)
    lab_calendar["next"] = {d: d + timedelta(days=1) for d in dates}

    monkeypatch.setattr(trainer, "session_scope", fake_scope)
    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)

    captured = []
    orig_fit = trainer.fit_calibrator

    def wrapped_fit(raw_scores, y_true, method="auto"):
        captured.append((np.asarray(raw_scores, dtype=float).copy(), np.asarray(y_true).copy()))
        return orig_fit(raw_scores, y_true, method=method)

    monkeypatch.setattr(trainer, "fit_calibrator", wrapped_fit)

    result = trainer.run_rolling_train(test_date)
    assert result["status"] == "evaluated"
    assert result["holdout_used_for_calibration"] is False
    assert result["calibration_method"] in ("platt", "isotonic", "uncalibrated")
    assert result["segments"]["early_stop"]["rows"] == 20
    assert (tmp_path / "model_20260501.pkl").exists()
    assert (tmp_path / "calibrator_20260501.pkl").exists()

    assert len(captured) == 1
    first_scores, first_y = captured[0]
    assert len(first_scores) == result["segments"]["early_stop"]["rows"] == 20
    assert int(first_y.sum()) == 6  # 2 个交易日 × 每日 3 个正样本

    # 只翻转 holdout 标签后重跑：校准器拟合输入必须完全一致
    holdout_dates = set(dates[24:])
    lab_calendar["labels"].update(_day_labels(dates, invert_dates=holdout_dates))
    second = trainer.run_rolling_train(test_date)
    assert second["status"] == "evaluated"
    assert len(captured) == 2
    second_scores, second_y = captured[1]
    np.testing.assert_array_equal(first_scores, second_scores)
    np.testing.assert_array_equal(first_y, second_y)


# ---------------------------------------------------------------------------
# F-3: sidecar 持久化与旧模型兼容
# ---------------------------------------------------------------------------

def _small_model():
    import lightgbm as lgb

    rng = np.random.RandomState(3)
    X = rng.rand(40, 7)
    y = (X[:, 0] > 0.5).astype(int)
    return lgb.train(
        {"objective": "binary", "verbosity": -1, "min_data_in_leaf": 5},
        lgb.Dataset(X, label=y),
        num_boost_round=5,
    )


def _seed_predict_features(session, day, codes=("000001", "000002")):
    rows = []
    for idx, code in enumerate(codes):
        rows.append(
            StockFeatures(
                trade_date=day,
                stock_code=code,
                stock_name=f"预测{code}",
                board_time_minutes=10 + idx * 30,
                seal_strength=0.02 + idx * 0.01,
                is_first_board=1,
                board_height=1 + idx,
                turnover_rate=5.0 + idx,
                prev_limit_up_count=40,
                prev_blink_rate=0.1,
            )
        )
    session.add_all(rows)
    session.flush()


def test_save_model_sidecar_roundtrip_records_prob_and_raw_score(
    session, fake_scope, monkeypatch, tmp_path
):
    """save_model + predict_for_date 应通过 sidecar 输出校准概率与 raw_score。"""
    import app.ml.trainer as trainer
    import app.ml.predictor as predictor

    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)
    monkeypatch.setattr(predictor, "session_scope", fake_scope)

    raw, y = _biased_synthetic_scores(seed=11, n=400)
    calibrator = fit_calibrator(raw[:200], y[:200], method="platt")
    assert calibrator.method == "platt"

    model = _small_model()
    model_path = trainer.save_model(model, "20260515", calibrator=calibrator)
    assert (tmp_path / "calibrator_20260515.pkl").exists()

    loaded_cal = trainer.load_calibrator(model_path)
    assert loaded_cal is not None and loaded_cal.method == "platt"
    assert trainer.load_calibrator(tmp_path / "missing_model.pkl") is None

    day = date(2026, 5, 15)
    _seed_predict_features(session, day)
    df, version = predictor.predict_for_date(day)

    assert version == "20260515"
    assert {"limit_up_prob", "raw_score", "calibration_method"}.issubset(df.columns)
    assert set(df["calibration_method"]) == {"platt"}
    np.testing.assert_allclose(
        df["limit_up_prob"].values,
        calibrator.transform(df["raw_score"].values),
        atol=1e-9,
    )
    assert df["limit_up_prob"].is_monotonic_decreasing
    assert not np.allclose(df["limit_up_prob"].values, df["raw_score"].values)


def test_legacy_model_without_sidecar_falls_back_to_uncalibrated(
    session, fake_scope, monkeypatch, tmp_path
):
    """旧版只有 model_*.pkl、无校准器 sidecar 时必须兼容回落为 uncalibrated。"""
    import app.ml.trainer as trainer
    import app.ml.predictor as predictor

    monkeypatch.setattr(trainer, "MODEL_DIR", tmp_path)
    monkeypatch.setattr(predictor, "session_scope", fake_scope)

    model = _small_model()
    trainer.save_model(model, "20260501")
    assert list(tmp_path.glob("calibrator_*.pkl")) == []

    day = date(2026, 5, 2)
    _seed_predict_features(session, day)
    df, version = predictor.predict_for_date(day)

    assert version == "20260501"
    assert set(df["calibration_method"]) == {"uncalibrated"}
    np.testing.assert_allclose(df["limit_up_prob"].values, df["raw_score"].values)
    assert all(0.0 <= p <= 1.0 for p in df["limit_up_prob"])
