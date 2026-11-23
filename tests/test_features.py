"""app/ml/features.py 测试 —— 纯函数特征计算（对应旧 test_features.py 的纯函数部分）。"""

from app.ml.features import (
    compute_board_time_minutes,
    compute_is_first_board,
    compute_seal_strength,
    get_feature_columns,
)


class TestComputeBoardTimeMinutes:
    def test_normal(self):
        assert compute_board_time_minutes("09:30:00") == 0
        assert compute_board_time_minutes("09:45:00") == 15
        assert compute_board_time_minutes("10:00:00") == 30
        assert compute_board_time_minutes("14:30:00") == 300

    def test_hh_mm_format(self):
        """两位时间格式（无秒）同样可解析。"""
        assert compute_board_time_minutes("09:30") == 0
        assert compute_board_time_minutes("10:15") == 45

    def test_akshare_hhmmss_format(self):
        """AKShare 涨停池返回的是 HHMMSS 无分隔格式。"""
        assert compute_board_time_minutes("092501") == 0   # 集合竞价封板
        assert compute_board_time_minutes("093000") == 0
        assert compute_board_time_minutes("101501") == 45
        assert compute_board_time_minutes("145959") == 329

    def test_edge_cases(self):
        assert compute_board_time_minutes(None) is None
        assert compute_board_time_minutes("") is None
        assert compute_board_time_minutes("invalid") is None
        assert compute_board_time_minutes("09:29:59") == 0  # 早于开盘视为竞价封板
        assert compute_board_time_minutes("256100") is None  # 非法时分


class TestComputeIsFirstBoard:
    def test_first_board(self):
        assert compute_is_first_board(1) == 1
        assert compute_is_first_board(0) == 1

    def test_not_first_board(self):
        assert compute_is_first_board(2) == 0
        assert compute_is_first_board(5) == 0

    def test_none(self):
        assert compute_is_first_board(None) is None


class TestComputeSealStrength:
    def test_normal(self):
        assert compute_seal_strength(5000, 100) == 50.0

    def test_invalid_inputs(self):
        """缺失数据返回 None（模型按缺失处理），不能伪装成 0 强度。"""
        assert compute_seal_strength(None, 100) is None
        assert compute_seal_strength(5000, 0) is None
        assert compute_seal_strength(5000, None) is None
        assert compute_seal_strength(5000, -100) is None


def test_get_feature_columns():
    """验证特征列列表：仅保留可计算的 7 列，不含永久缺失列与 label。"""
    cols = get_feature_columns()
    assert isinstance(cols, list)
    assert len(cols) == 7
    assert "board_time_minutes" in cols
    assert "seal_strength" in cols
    assert "gap_pct" not in cols
    assert "day_range_pct" not in cols
    assert "prev_market_sent_idx" not in cols
    assert "label" not in cols


def test_coerce_numeric_frame_preserves_nan():
    """全 NULL / 非数值列应转成 NaN，而不是被填成 0。"""
    import pandas as pd
    from app.ml.features import coerce_numeric_frame

    df = pd.DataFrame({
        "a": [1, None, "3.5"],
        "b": [None, None, None],
        "c": ["x", "2", None],
    })
    out = coerce_numeric_frame(df)
    assert out.dtypes.tolist() == ["float64"] * 3
    assert out["a"].tolist()[0] == 1.0
    assert out["a"].isna().iloc[1]
    assert out["b"].isna().all()
    assert out["c"].isna().tolist() == [True, False, True]
