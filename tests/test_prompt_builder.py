"""prompt_builder.py 测试 —— 中文提示词构建。"""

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


def test_get_market_overview_with_data(session, monkeypatch):
    """Verify market overview contains expected fields."""
    from db import DailySentiment
    from prompt_builder import get_market_overview

    monkeypatch.setattr("prompt_builder.get_session", lambda: session)

    s = DailySentiment(
        trade_date=date(2025, 1, 3),
        up_count=2000,
        down_count=1500,
        limit_up_count=50,
        limit_down_count=10,
        blinked_count=5,
        max_board_height=6,
        blink_rate=0.0909,
    )
    session.add(s)
    session.flush()

    overview = get_market_overview(date(2025, 1, 3))
    assert "2025-01-03" in overview
    assert "2000" in overview
    assert "50" in overview
    assert "9.1%" in overview  # blink_rate * 100
    assert "6板" in overview


def test_get_market_overview_no_data(session, monkeypatch):
    """Verify overview works when no sentiment data exists."""
    from prompt_builder import get_market_overview

    monkeypatch.setattr("prompt_builder.get_session", lambda: session)

    overview = get_market_overview(date(2099, 12, 31))
    assert "数据暂缺" in overview or "2099" in overview


def test_get_top_candidates(session, monkeypatch):
    """Verify top candidates are returned in correct order."""
    from db import ModelPrediction
    from prompt_builder import get_top_candidates

    monkeypatch.setattr("prompt_builder.get_session", lambda: session)

    p1 = ModelPrediction(
        trade_date=date(2025, 1, 3),
        stock_code="000001",
        stock_name="test1",
        limit_up_prob=0.8,
    )
    p2 = ModelPrediction(
        trade_date=date(2025, 1, 3),
        stock_code="000002",
        stock_name="test2",
        limit_up_prob=0.6,
    )
    p3 = ModelPrediction(
        trade_date=date(2025, 1, 3),
        stock_code="000003",
        stock_name="test3",
        limit_up_prob=0.4,
    )
    session.add_all([p1, p2, p3])
    session.flush()

    df = get_top_candidates(date(2025, 1, 3), top_n=2)
    assert len(df) == 2
    assert df.iloc[0]["stock_code"] == "000001"  # Highest prob first
    assert df.iloc[0]["limit_up_prob"] == 0.8


def test_get_top_candidates_empty(session, monkeypatch):
    """Verify empty DataFrame when no predictions."""
    from prompt_builder import get_top_candidates

    monkeypatch.setattr("prompt_builder.get_session", lambda: session)
    df = get_top_candidates(date(2099, 12, 31))
    assert df.empty


def test_build_prompt(session, monkeypatch):
    """Verify full prompt is built without errors."""
    from db import DailySentiment, ModelPrediction
    from prompt_builder import build_prompt

    monkeypatch.setattr("prompt_builder.get_session", lambda: session)

    s = DailySentiment(
        trade_date=date(2025, 1, 3),
        up_count=2000,
        down_count=1500,
        limit_up_count=50,
        max_board_height=6,
        blink_rate=0.1,
    )
    session.add(s)

    p = ModelPrediction(
        trade_date=date(2025, 1, 3),
        stock_code="000001",
        stock_name="test",
        limit_up_prob=0.75,
    )
    session.add(p)
    session.flush()

    prompt = build_prompt(date(2025, 1, 3))
    assert len(prompt) > 0
    assert "2025-01-03" in prompt
    assert "000001" in prompt
    assert "3~5" in prompt
    assert "JSON" in prompt
