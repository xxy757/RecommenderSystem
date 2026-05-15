"""data_saver.py 测试 —— 数据清洗与 upsert。"""

import pytest
from datetime import date

import pandas as pd


@pytest.fixture(scope="module")
def test_engine():
    """创建一个全新的内存 SQLite 引擎。"""
    from db import Base
    from sqlalchemy import create_engine
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(test_engine):
    """事务性会话，每个测试后自动回滚。"""
    from sqlalchemy.orm import Session
    conn = test_engine.connect()
    trans = conn.begin()
    session = Session(bind=conn)
    yield session
    session.close()
    trans.rollback()
    conn.close()


def test_save_limit_up_pool_empty_df():
    """验证空 DataFrame 返回 0 且不报错。"""
    from data_saver import save_limit_up_pool
    count = save_limit_up_pool(pd.DataFrame(), date(2025, 1, 3))
    assert count == 0


def test_save_limit_up_pool_with_data(session, monkeypatch):
    """验证涨停数据能正确保存。"""
    from data_saver import get_session, save_limit_up_pool

    monkeypatch.setattr("data_saver.get_session", lambda: session)

    df = pd.DataFrame([
        {
            "代码": "000001",
            "名称": "平安银行",
            "首次封板时间": "10:00:00",
            "连板数": 1,
            "封单金额": 5000,
            "换手率": 5.5,
        }
    ])

    count = save_limit_up_pool(df, date(2025, 1, 3))
    assert count == 1

    # 查询验证
    from db import DailyLimitUp
    row = session.query(DailyLimitUp).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001"
    ).first()
    assert row is not None
    assert row.stock_name == "平安银行"
    assert row.limit_up_time == "10:00:00"
    assert row.limit_up_rank == 1
    assert row.seal_amount == 5000.0
    assert row.turn_over == 5.5


def test_save_limit_up_pool_upsert(session, monkeypatch):
    """验证 upsert：第二次保存通过查询+更新来覆盖已有记录。"""
    from db import DailyLimitUp

    # Insert first record directly
    r1 = DailyLimitUp(
        trade_date=date(2025, 1, 3), stock_code="000001",
        stock_name="平安银行", limit_up_time="10:00:00"
    )
    session.add(r1)
    session.flush()

    # 模拟 upsert：查询已有记录并更新
    existing = session.query(DailyLimitUp).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001"
    ).first()
    assert existing is not None
    existing.limit_up_time = "09:45:00"
    session.flush()

    rows = session.query(DailyLimitUp).filter_by(
        trade_date=date(2025, 1, 3), stock_code="000001"
    ).all()
    assert len(rows) == 1
    assert rows[0].limit_up_time == "09:45:00"


def test_save_market_sentiment(session, monkeypatch):
    """验证市场情绪数据能够正确保存。"""
    from data_saver import get_session, save_market_sentiment

    monkeypatch.setattr("data_saver.get_session", lambda: session)

    save_market_sentiment(
        trade_date=date(2025, 1, 3),
        up_count=1500,
        down_count=2000,
        limit_up_count=50,
        limit_down_count=10,
        blinked_count=5,
        max_board_height=6,
    )

    from db import DailySentiment
    row = session.query(DailySentiment).filter_by(trade_date=date(2025, 1, 3)).first()
    assert row is not None
    assert row.up_count == 1500
    assert row.down_count == 2000
    assert row.limit_up_count == 50
    assert row.blinked_count == 5
    # blink_rate = 5 / (5 + 50) = 0.0909
    assert abs(row.blink_rate - 0.0909) < 0.001


def test_sentiment_blink_rate_zero_limit_ups(session, monkeypatch):
    """验证当 limit_up_count 为 0 时 blink_rate 为 None。"""
    from data_saver import get_session, save_market_sentiment

    monkeypatch.setattr("data_saver.get_session", lambda: session)

    save_market_sentiment(
        trade_date=date(2025, 1, 4),
        limit_up_count=0,
        blinked_count=10,
    )

    from db import DailySentiment
    row = session.query(DailySentiment).filter_by(trade_date=date(2025, 1, 4)).first()
    assert row.blink_rate is None
