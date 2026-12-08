"""app/services/track_service.py 测试（对应旧 test_tracker.py）。"""

from datetime import date

import pandas as pd

from app.models.orm import Recommendation, DailyLimitUp, TrackResult
from app.repository.recommendation_repo import RecommendationRepository
from app.repository.limit_up_repo import LimitUpRepository
from app.services.track_service import TrackService


def _daily_df(open_=10.0, high=11.0, close=10.5, pre_close=10.0):
    """构造 fetch_stock_daily 的返回（已重命名为英文列）。"""
    return pd.DataFrame([{
        "open": open_, "high": high, "close": close, "pre_close": pre_close,
    }])


def test_track_yesterday_full_path(session, fake_scope, monkeypatch):
    """验证完整跟踪链路：找昨日推荐 → 定位 T+1 → 计算收益 → 入库。"""
    monkeypatch.setattr("app.services.track_service.session_scope", fake_scope)
    monkeypatch.setattr("app.services.track_service.fetch_stock_daily", lambda code, dt: _daily_df())

    # 2025-01-03 的推荐（周五）
    RecommendationRepository(session).save_recommendations(
        [{"stock_code": "000001", "stock_name": "test1", "rank": 1}],
        date(2025, 1, 3),
    )
    # 2025-01-03（推荐日）需有涨停数据，track_yesterday 才能回溯到它
    LimitUpRepository(session).save_from_dataframe(
        pd.DataFrame([{"代码": "000001", "名称": "test1", "首次封板时间": "10:00:00", "连板数": 1}]),
        date(2025, 1, 3),
    )
    # 2025-01-06（周一）有涨停数据 → 作为 T+1 跟踪日
    LimitUpRepository(session).save_from_dataframe(
        pd.DataFrame([{"代码": "000001", "名称": "test1", "首次封板时间": "10:00:00", "连板数": 1}]),
        date(2025, 1, 6),
    )
    session.flush()

    count = TrackService().track_yesterday(date(2025, 1, 6))
    assert count == 1

    row = session.query(TrackResult).filter_by(
        rec_date=date(2025, 1, 3), stock_code="000001"
    ).first()
    assert row is not None
    assert row.track_date == date(2025, 1, 6)
    assert row.max_return == 10.0    # (11-10)/10*100
    assert row.close_return == 5.0   # (10.5-10)/10*100
    assert row.is_hit == 0           # 5.0 < 9.8
    assert row.rec_rank == 1


def test_track_hit_when_limit_up(session, fake_scope, monkeypatch):
    """验证收盘涨幅 >= 9.8% 时 is_hit=1。"""
    monkeypatch.setattr("app.services.track_service.session_scope", fake_scope)
    monkeypatch.setattr(
        "app.services.track_service.fetch_stock_daily",
        lambda code, dt: _daily_df(open_=10.0, high=11.5, close=11.0),
    )

    RecommendationRepository(session).save_recommendations(
        [{"stock_code": "000001", "stock_name": "test1", "rank": 1}],
        date(2025, 1, 3),
    )
    # 推荐日（01-03）与跟踪日（01-06）都需有涨停数据
    LimitUpRepository(session).save_from_dataframe(
        pd.DataFrame([{"代码": "000001", "名称": "test1", "首次封板时间": "10:00:00", "连板数": 1}]),
        date(2025, 1, 3),
    )
    LimitUpRepository(session).save_from_dataframe(
        pd.DataFrame([{"代码": "000001", "名称": "test1", "首次封板时间": "10:00:00", "连板数": 1}]),
        date(2025, 1, 6),
    )
    session.flush()

    TrackService().track_yesterday(date(2025, 1, 6))
    row = session.query(TrackResult).filter_by(rec_date=date(2025, 1, 3)).first()
    assert row.is_hit == 1
    assert row.max_return == 15.0


def test_track_no_recommendations(session, fake_scope, monkeypatch):
    """验证无推荐记录时返回 0。"""
    monkeypatch.setattr("app.services.track_service.session_scope", fake_scope)
    assert TrackService().track_yesterday(date(2025, 1, 6)) == 0


def test_track_no_track_date(session, fake_scope, monkeypatch):
    """验证无 T+1 数据时返回 0 且不写库。"""
    monkeypatch.setattr("app.services.track_service.session_scope", fake_scope)

    RecommendationRepository(session).save_recommendations(
        [{"stock_code": "000001", "stock_name": "test1", "rank": 1}],
        date(2025, 1, 3),
    )
    session.flush()

    assert TrackService().track_yesterday(date(2025, 1, 6)) == 0
    assert session.query(TrackResult).count() == 0


def test_compute_tracking_handles_empty_daily(session, fake_scope, monkeypatch):
    """验证个股无行情数据时记录 None 收益而非报错。"""
    monkeypatch.setattr("app.services.track_service.session_scope", fake_scope)
    monkeypatch.setattr(
        "app.services.track_service.fetch_stock_daily",
        lambda code, dt: pd.DataFrame(),
    )

    RecommendationRepository(session).save_recommendations(
        [{"stock_code": "000001", "stock_name": "test1", "rank": 1}],
        date(2025, 1, 3),
    )
    session.flush()

    results = TrackService()._compute_tracking(
        session.query(Recommendation).all(),
        date(2025, 1, 3), date(2025, 1, 6),
    )
    assert len(results) == 1
    assert results[0]["max_return"] is None
    assert results[0]["is_hit"] is None


def test_board_specific_hit_thresholds(session, fake_scope, monkeypatch):
    """验证不同板块的涨停判定阈值：创业板(20%)、主板(10%)、ST股(5%)。"""
    monkeypatch.setattr("app.services.track_service.session_scope", fake_scope)

    # 300xxx 涨 15%（未满 20%，未命中）；300xxx 涨 20%（命中）；ST 股涨 5%（命中）
    daily_map = {
        "300001": _daily_df(open_=10.0, high=11.5, close=11.5, pre_close=10.0),   # +15%
        "300002": _daily_df(open_=10.0, high=12.0, close=12.0, pre_close=10.0),   # +20%
        "600001": _daily_df(open_=10.0, high=10.5, close=10.5, pre_close=10.0),   # +5% (ST)
    }
    monkeypatch.setattr(
        "app.services.track_service.fetch_stock_daily",
        lambda code, dt: daily_map[code],
    )

    RecommendationRepository(session).save_recommendations(
        [
            {"stock_code": "300001", "stock_name": "创业未封", "rank": 1},
            {"stock_code": "300002", "stock_name": "创业封板", "rank": 2},
            {"stock_code": "600001", "stock_name": "ST测试", "rank": 3},
        ],
        date(2025, 1, 3),
    )
    session.flush()

    results = TrackService()._compute_tracking(
        session.query(Recommendation).order_by(Recommendation.rank).all(),
        date(2025, 1, 3), date(2025, 1, 6),
    )
    assert results[0]["is_hit"] == 0  # 300001 +15% < 19.6%
    assert results[1]["is_hit"] == 1  # 300002 +20% >= 19.6%
    assert results[2]["is_hit"] == 1  # ST +5% >= 4.8%
