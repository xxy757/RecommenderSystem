"""data_fetcher.py 测试 —— 带重试机制的 AKShare 数据获取接口。"""

import pytest
import pandas as pd


def test_retry_returns_empty_df_on_failure():
    """验证 _retry 在所有重试失败后返回空 DataFrame。"""
    from data_fetcher import _retry

    call_count = 0

    def always_fail():
        nonlocal call_count
        call_count += 1
        raise RuntimeError("network error")

    result = _retry(always_fail)
    assert result.empty
    assert call_count == 3  # 最大重试次数


def test_retry_succeeds_on_retry():
    """验证 _retry 在后续尝试成功时返回有效数据。"""
    from data_fetcher import _retry

    call_count = 0

    def fail_then_succeed():
        nonlocal call_count
        call_count += 1
        if call_count < 2:
            raise RuntimeError("fail")
        return pd.DataFrame({"a": [1]})

    result = _retry(fail_then_succeed)
    assert not result.empty
    assert call_count == 2


def test_retry_returns_none_as_empty_df():
    """验证 _retry 将 None 返回值转换为空 DataFrame。"""
    from data_fetcher import _retry

    def returns_none():
        return None

    result = _retry(returns_none)
    assert result.empty


def test_fetch_limit_up_pool_no_data(monkeypatch):
    """验证 AKShare 无数据返回时能优雅处理。"""
    import data_fetcher

    def mock_zt_pool(date):
        return pd.DataFrame()

    monkeypatch.setattr(data_fetcher, "MAX_RETRIES", 1)
    monkeypatch.setattr(data_fetcher, "RETRY_DELAY", 0)

    with pytest.MonkeyPatch.context() as mp:
        import akshare
        mp.setattr(akshare, "stock_zt_pool_em", mock_zt_pool)
        result = data_fetcher.fetch_limit_up_pool("20250103")
        assert result is not None
        assert isinstance(result, pd.DataFrame)


def test_date_helpers():
    """验证日期格式转换辅助函数。"""
    from data_fetcher import _parse_akshare_date
    from datetime import date

    assert _parse_akshare_date("2025-01-03") == date(2025, 1, 3)
    assert _parse_akshare_date("20250103") == date(2025, 1, 3)
    assert _parse_akshare_date("") is None
    assert _parse_akshare_date(None) is None


def test_fetch_concept_boards_returns_dataframe():
    """冒烟测试：fetch_concept_boards 返回 DataFrame。"""
    from data_fetcher import fetch_concept_boards
    result = fetch_concept_boards()
    assert isinstance(result, pd.DataFrame)


def test_fetch_sector_detail_returns_dataframe():
    """冒烟测试：fetch_sector_detail 返回 DataFrame。"""
    from data_fetcher import fetch_sector_detail
    result = fetch_sector_detail("BK1188")
    assert isinstance(result, pd.DataFrame)
