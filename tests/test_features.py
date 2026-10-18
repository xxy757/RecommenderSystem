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

    def test_edge_cases(self):
        assert compute_board_time_minutes(None) is None
        assert compute_board_time_minutes("") is None
        assert compute_board_time_minutes("invalid") is None
        assert compute_board_time_minutes("09:29:59") is None  # 早于开盘，视为无效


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
        assert compute_seal_strength(None, 100) == 0.0
        assert compute_seal_strength(5000, 0) == 0.0
        assert compute_seal_strength(5000, None) == 0.0
        assert compute_seal_strength(5000, -100) == 0.0


def test_get_feature_columns():
    """验证特征列列表：10 列、含关键特征、不含 label。"""
    cols = get_feature_columns()
    assert isinstance(cols, list)
    assert len(cols) == 10
    assert "board_time_minutes" in cols
    assert "seal_strength" in cols
    assert "prev_market_sent_idx" in cols
    assert "label" not in cols
