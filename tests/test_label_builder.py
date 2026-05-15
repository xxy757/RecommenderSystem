"""label_builder.py 测试 —— T+1 标签计算。"""

import pytest
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session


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


def test_get_next_trading_day_found(session, monkeypatch):
    """Verify next trading day is found when data exists."""
    from db import DailyLimitUp
    from utils.trade_date import get_next_trading_day

    # Insert T+2 trading data
    r = DailyLimitUp(
        trade_date=date(2025, 1, 6),
        stock_code="000001",
        stock_name="test",
    )
    session.add(r)
    session.flush()

    next_date = get_next_trading_day(session, date(2025, 1, 3))
    assert next_date == date(2025, 1, 6)


def test_get_next_trading_day_not_found(session, monkeypatch):
    """Verify None when no future trading data exists."""
    from utils.trade_date import get_next_trading_day

    next_date = get_next_trading_day(session, date(2025, 12, 31))
    assert next_date is None


def test_compute_labels_for_date(session, monkeypatch):
    """Verify labels computed correctly: stocks hitting limit-up next day get label=1."""
    from db import DailyLimitUp, StockFeatures
    from label_builder import compute_labels_for_date

    monkeypatch.setattr("label_builder.get_session", lambda: session)

    # Insert limit-up on T+1 for stock A (should get label=1)
    r1 = DailyLimitUp(
        trade_date=date(2025, 1, 6),
        stock_code="000001",
        stock_name="平安银行",
    )
    session.add(r1)

    # Insert features for T for two stocks
    f1 = StockFeatures(
        trade_date=date(2025, 1, 3),
        stock_code="000001",
        stock_name="平安银行",
        label=None,
    )
    f2 = StockFeatures(
        trade_date=date(2025, 1, 3),
        stock_code="000002",
        stock_name="万科A",
        label=None,
    )
    session.add_all([f1, f2])
    session.flush()

    count = compute_labels_for_date(date(2025, 1, 3))
    assert count == 2

    # Check labels
    f1_labeled = session.query(StockFeatures).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001"
    ).first()
    f2_labeled = session.query(StockFeatures).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000002"
    ).first()
    assert f1_labeled.label == 1
    assert f2_labeled.label == 0


def test_compute_labels_skips_already_labeled(session, monkeypatch):
    """Verify already-labeled features are not re-labeled."""
    from db import DailyLimitUp, StockFeatures
    from label_builder import compute_labels_for_date

    monkeypatch.setattr("label_builder.get_session", lambda: session)

    r1 = DailyLimitUp(
        trade_date=date(2025, 1, 6),
        stock_code="000001",
        stock_name="test",
    )
    session.add(r1)

    f1 = StockFeatures(
        trade_date=date(2025, 1, 3),
        stock_code="000001",
        stock_name="test",
        label=1,  # Already labeled
    )
    f2 = StockFeatures(
        trade_date=date(2025, 1, 3),
        stock_code="000002",
        stock_name="test2",
        label=None,  # Not yet labeled
    )
    session.add_all([f1, f2])
    session.flush()

    count = compute_labels_for_date(date(2025, 1, 3))
    # Should only label f2 (1 record)
    assert count == 1

    f2_labeled = session.query(StockFeatures).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000002"
    ).first()
    assert f2_labeled.label == 0


def test_compute_labels_no_next_date(session, monkeypatch):
    """Verify 0 for no next trading day."""
    from label_builder import compute_labels_for_date

    monkeypatch.setattr("label_builder.get_session", lambda: session)

    count = compute_labels_for_date(date(2025, 12, 31))
    assert count == 0
