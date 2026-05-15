"""tracker.py 测试 —— T+1 收益跟踪。"""

import pytest
from datetime import date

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


def test_compute_tracking(session, monkeypatch):
    """Verify tracking computes returns from stock data."""
    from db import Recommendation, DailyLimitUp
    from tracker import compute_tracking

    monkeypatch.setattr("tracker.get_session", lambda: session)
    monkeypatch.setattr(
        "tracker.fetch_stock_daily",
        lambda code, dt: type("EmptyDF", (), {"empty": True})(),
    )

    # Insert recommendations
    r1 = Recommendation(
        trade_date=date(2025, 1, 3),
        stock_code="000001",
        stock_name="test1",
        rank=1,
    )
    r2 = Recommendation(
        trade_date=date(2025, 1, 3),
        stock_code="000002",
        stock_name="test2",
        rank=2,
    )
    session.add_all([r1, r2])

    # Insert tracking day data (one stock hit limit-up, one did not)
    lu1 = DailyLimitUp(
        trade_date=date(2025, 1, 6),
        stock_code="000001",
        stock_name="test1",
        open_price=10.0,
        high_price=11.0,
        close_price=10.5,
        pre_close=10.0,
    )
    session.add(lu1)
    session.flush()

    results = compute_tracking(date(2025, 1, 3), date(2025, 1, 6))
    assert len(results) == 2

    # Stock 000001: hit limit-up
    r1_res = next(r for r in results if r["stock_code"] == "000001")
    assert r1_res["is_hit"] == 1
    assert r1_res["max_return"] == 10.0  # (11-10)/10*100
    assert r1_res["close_return"] == 5.0  # (10.5-10)/10*100

    # Stock 000002: did not hit limit-up
    r2_res = next(r for r in results if r["stock_code"] == "000002")
    assert r2_res["is_hit"] == 0
    assert r2_res["max_return"] is None  # No price data available


def test_compute_tracking_empty(session, monkeypatch):
    """Verify empty list when no recommendations exist."""
    from tracker import compute_tracking

    monkeypatch.setattr("tracker.get_session", lambda: session)

    results = compute_tracking(date(2099, 12, 31), date(2100, 1, 3))
    assert results == []


def test_save_tracking_results(session, monkeypatch):
    """Verify tracking results are saved correctly."""
    from db import TrackResult
    from tracker import save_tracking_results

    monkeypatch.setattr("tracker.get_session", lambda: session)

    results = [
        {
            "rec_date": date(2025, 1, 3),
            "track_date": date(2025, 1, 6),
            "stock_code": "000001",
            "stock_name": "test1",
            "open_price": 10.0,
            "high_price": 11.0,
            "close_price": 10.5,
            "max_return": 10.0,
            "close_return": 5.0,
            "is_hit": 1,
            "rec_rank": 1,
        }
    ]

    count = save_tracking_results(results, date(2025, 1, 3), date(2025, 1, 6))
    assert count == 1

    row = session.query(TrackResult).filter_by(
        rec_date=date(2025, 1, 3),
        track_date=date(2025, 1, 6),
        stock_code="000001",
    ).first()
    assert row is not None
    assert row.max_return == 10.0
    assert row.is_hit == 1


def test_save_tracking_results_empty():
    """Verify empty results returns 0."""
    from tracker import save_tracking_results

    count = save_tracking_results([], date(2025, 1, 3), date(2025, 1, 6))
    assert count == 0


def test_is_trading_day():
    """Verify weekend detection."""
    from scheduler import is_trading_day
    from datetime import datetime

    # Monday
    assert is_trading_day(datetime(2025, 1, 6)) is True
    # Saturday
    assert is_trading_day(datetime(2025, 1, 4)) is False
    # Sunday
    assert is_trading_day(datetime(2025, 1, 5)) is False
