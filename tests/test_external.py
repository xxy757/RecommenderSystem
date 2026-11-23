"""app/external/akshare_client.py 测试 —— 重试机制与日期解析（对应旧 test_data_fetcher.py）。

不发起真实网络请求：全部 fetch 函数通过 monkeypatch akshare 接口。
"""

from datetime import date

import pandas as pd
import pytest

import app.external.akshare_client as akc
from app.models.orm import DailyLimitUp
from app.repository.sentiment_repo import SentimentRepository


# ---------------------------------------------------------------------------
# _retry 装饰器
# ---------------------------------------------------------------------------

def test_retry_returns_empty_df_on_failure(monkeypatch):
    """验证所有重试失败后返回空 DataFrame，重试次数为 MAX_RETRIES。"""
    monkeypatch.setattr(akc, "MAX_RETRIES", 3)
    monkeypatch.setattr(akc, "RETRY_DELAY", 0)

    call_count = 0

    def always_fail():
        nonlocal call_count
        call_count += 1
        raise RuntimeError("network error")

    result = akc._retry(always_fail)
    assert result.empty
    assert call_count == 3


def test_retry_succeeds_on_retry(monkeypatch):
    """验证后续尝试成功时返回有效数据。"""
    monkeypatch.setattr(akc, "RETRY_DELAY", 0)

    call_count = 0

    def fail_then_succeed():
        nonlocal call_count
        call_count += 1
        if call_count < 2:
            raise RuntimeError("fail")
        return pd.DataFrame({"a": [1]})

    result = akc._retry(fail_then_succeed)
    assert not result.empty
    assert call_count == 2


def test_retry_returns_none_as_empty_df():
    """验证 None 返回值被转换为空 DataFrame。"""
    result = akc._retry(lambda: None)
    assert result.empty


# ---------------------------------------------------------------------------
# fetch 函数（mock akshare，无网络）
# ---------------------------------------------------------------------------

def test_fetch_limit_up_pool_no_data(monkeypatch):
    """验证 akshare 无数据时优雅返回空 DataFrame。"""
    import akshare

    monkeypatch.setattr(akc, "RETRY_DELAY", 0)
    monkeypatch.setattr(akshare, "stock_zt_pool_em", lambda date: pd.DataFrame())
    result = akc.fetch_limit_up_pool("20250103")
    assert isinstance(result, pd.DataFrame)
    assert result.empty


def test_fetch_limit_up_pool_with_data(monkeypatch):
    """验证正常数据透传。"""
    import akshare

    monkeypatch.setattr(akc, "RETRY_DELAY", 0)
    monkeypatch.setattr(
        akshare, "stock_zt_pool_em",
        lambda date: pd.DataFrame([{"代码": "000001", "名称": "平安银行"}]),
    )
    result = akc.fetch_limit_up_pool("20250103")
    assert len(result) == 1


def test_fetch_stock_daily_pre_close_computed(monkeypatch):
    """验证 pre_close 由 close 与 pct_change 反推。"""
    import akshare

    monkeypatch.setattr(akc, "RETRY_DELAY", 0)
    monkeypatch.setattr(
        akshare, "stock_zh_a_hist",
        lambda **kw: pd.DataFrame([{"收盘": 11.0, "涨跌幅": 10.0}]),
    )
    df = akc.fetch_stock_daily("000001", "20250103")
    assert "pre_close" in df.columns
    assert abs(df.iloc[0]["pre_close"] - 10.0) < 0.01  # 11 / 1.1
    assert "close" in df.columns  # 中文列已重命名


# ---------------------------------------------------------------------------
# 日期解析
# ---------------------------------------------------------------------------

def test_parse_akshare_date():
    """验证多种日期格式解析与非法输入。"""
    assert akc._parse_akshare_date("2025-01-03") == date(2025, 1, 3)
    assert akc._parse_akshare_date("20250103") == date(2025, 1, 3)
    assert akc._parse_akshare_date("") is None
    assert akc._parse_akshare_date(None) is None
    assert akc._parse_akshare_date("garbage") is None


# ---------------------------------------------------------------------------
# DataService 集成（mock 外部拉取，验证入库链路）
# ---------------------------------------------------------------------------

def test_data_service_fetch_and_save(session, fake_scope, monkeypatch):
    """验证 DataService 完整链路：拉取涨停池+市场广度 → 双表入库。"""
    from app.services.data_service import DataService

    monkeypatch.setattr("app.services.data_service.session_scope", fake_scope)
    monkeypatch.setattr(
        "app.services.data_service.fetch_limit_up_pool",
        lambda d: pd.DataFrame([
            {"代码": "000001", "名称": "平安银行", "首次封板时间": "10:00:00",
             "连板数": 3, "封单金额": 5000, "换手率": 5.5},
            {"代码": "000002", "名称": "万科A", "首次封板时间": "09:45:00",
             "连板数": 1, "封单金额": 8000, "换手率": 8.0},
        ]),
    )
    monkeypatch.setattr(
        "app.services.data_service.fetch_market_breadth",
        lambda d: pd.DataFrame([{"上涨家数": 2000, "下跌家数": 1500, "跌停家数": 5}]),
    )
    monkeypatch.setattr(
        "app.services.data_service.fetch_previous_limit_up_performance",
        lambda d: pd.DataFrame(),
    )

    today = date.today()
    result = DataService().fetch_and_save(today)
    assert result["limit_up_count"] == 2
    assert result["failed_tasks"] == []

    # 双表验证
    assert session.query(DailyLimitUp).filter_by(
        trade_date=today).count() == 2
    sentiment = SentimentRepository(session).get_by_date(today)
    assert sentiment.up_count == 2000
    assert sentiment.max_board_height == 3  # 连板数最大值


def test_data_service_skips_realtime_breadth_for_history(session, fake_scope, monkeypatch):
    """历史日期不能写入运行时刻的实时广度（跨日污染）。"""
    from app.services.data_service import DataService

    monkeypatch.setattr("app.services.data_service.session_scope", fake_scope)
    monkeypatch.setattr(
        "app.services.data_service.fetch_limit_up_pool",
        lambda d: pd.DataFrame([{"代码": "000001", "名称": "平安银行", "首次封板时间": "10:00:00", "连板数": 1}]),
    )
    monkeypatch.setattr(
        "app.services.data_service.fetch_previous_limit_up_performance",
        lambda d: pd.DataFrame(),
    )
    called = {"breadth": False}

    def _breadth(d):
        called["breadth"] = True
        return pd.DataFrame([{"上涨家数": 2000, "下跌家数": 1500, "跌停家数": 5}])

    monkeypatch.setattr("app.services.data_service.fetch_market_breadth", _breadth)

    target = date(2025, 1, 3)
    DataService().fetch_and_save(target)
    assert called["breadth"] is False
    sentiment = SentimentRepository(session).get_by_date(target)
    assert sentiment.up_count is None
    assert sentiment.limit_up_count == 1
