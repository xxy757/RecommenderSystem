"""app/services/track_service.py 测试（对应旧 test_tracker.py）。"""

from datetime import date

import pandas as pd

from app.models.orm import Recommendation, DailyLimitUp, TrackResult
from app.repository.recommendation_repo import RecommendationRepository
from app.repository.limit_up_repo import LimitUpRepository
from app.services.track_service import TrackService


def _daily_df(open_=10.0, high=11.0, close=10.5, pre_close=10.0, low=None):
    """构造 fetch_stock_daily 的返回（已重命名为英文列）。"""
    row = {
        "open": open_, "high": high, "close": close, "pre_close": pre_close,
    }
    if low is not None:
        row["low"] = low
    return pd.DataFrame([row])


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
    assert row.low_price is None
    assert row.open_max_return == 10.0
    assert row.open_close_return == 5.0
    assert row.is_buyable == 1
    assert row.buyability_reason == "buyable"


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
    assert results[0]["is_buyable"] is None
    assert results[0]["buyability_reason"] == "missing_quote"
    assert results[0]["open_max_return"] is None
    assert results[0]["open_close_return"] is None
    assert results[0]["low_price"] is None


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


# ---------------------------------------------------------------------------
# XUE-24 日历与错日/补录约束
# ---------------------------------------------------------------------------

import json

from sqlalchemy import text

from app.repository.track_repo import TrackRepository


def _ensure_hub_tables(session):
    session.execute(text("""
        CREATE TABLE IF NOT EXISTS hub_snapshots (
            dataset TEXT NOT NULL, trade_date TEXT NOT NULL, snapshot_id TEXT NOT NULL,
            source TEXT NOT NULL, available_at TEXT NOT NULL, quality TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            PRIMARY KEY (dataset, trade_date, snapshot_id)
        )
    """))
    session.execute(text("""
        CREATE TABLE IF NOT EXISTS hub_current (
            dataset TEXT NOT NULL, trade_date TEXT NOT NULL, snapshot_id TEXT NOT NULL,
            PRIMARY KEY (dataset, trade_date)
        )
    """))


def _add_snapshot(session, trade_date, codes, *, available_at="2026-02-24T16:00:00+08:00"):
    _ensure_hub_tables(session)
    payload = json.dumps({"codes": codes})
    session.execute(text(
        "INSERT OR REPLACE INTO hub_snapshots VALUES "
        "('limit_up', :d, 's1', 'test', :avail, 'complete', :payload)"
    ), {"d": trade_date.isoformat(), "avail": available_at, "payload": payload})
    session.execute(text(
        "INSERT OR REPLACE INTO hub_current VALUES ('limit_up', :d, 's1')"
    ), {"d": trade_date.isoformat()})
    session.flush()


def test_track_long_holiday_and_track_yesterday_use_exact_calendar(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.track_service.session_scope", fake_scope)
    calls = []

    def _fetch(code, dt):
        calls.append(dt)
        return pd.DataFrame([{
            "日期": "2026-02-24",
            "open": 10.0, "high": 11.0, "close": 10.5, "pre_close": 10.0,
        }])

    monkeypatch.setattr("app.services.track_service.fetch_stock_daily", _fetch)
    RecommendationRepository(session).save_recommendations(
        [{"stock_code": "000001", "stock_name": "test1", "rank": 1}],
        date(2026, 2, 13),
    )
    _add_snapshot(session, date(2026, 2, 24), [])
    session.flush()

    assert TrackService().track_yesterday(date(2026, 2, 24)) == 1
    assert calls == ["20260224"]
    row = session.query(TrackResult).one()
    assert row.rec_date == date(2026, 2, 13)
    assert row.track_date == date(2026, 2, 24)
    assert row.max_return == 10.0
    assert row.close_return == 5.0


def test_track_rejects_wrong_date_row_from_daily_fetch(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.track_service.session_scope", fake_scope)
    monkeypatch.setattr(
        "app.services.track_service.fetch_stock_daily",
        lambda code, dt: pd.DataFrame([{
            "trade_date": "2025-01-07",
            "open": 10.0, "high": 11.0, "close": 11.0, "pre_close": 10.0,
        }]),
    )
    RecommendationRepository(session).save_recommendations(
        [{"stock_code": "000001", "stock_name": "test1", "rank": 1}],
        date(2025, 1, 3),
    )
    LimitUpRepository(session).save_from_dataframe(
        pd.DataFrame([{"代码": "000001", "名称": "test1"}]),
        date(2025, 1, 6),
    )
    session.flush()

    assert TrackService().track(date(2025, 1, 3)) == 1
    row = session.query(TrackResult).one()
    assert row.track_date == date(2025, 1, 6)
    assert row.open_price is None
    assert row.high_price is None
    assert row.close_price is None
    assert row.max_return is None
    assert row.close_return is None
    assert row.is_hit is None


def test_track_empty_daily_keeps_unknown_not_fabricated(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.track_service.session_scope", fake_scope)
    monkeypatch.setattr("app.services.track_service.fetch_stock_daily", lambda code, dt: pd.DataFrame())
    RecommendationRepository(session).save_recommendations(
        [{"stock_code": "000001", "stock_name": "test1", "rank": 1}],
        date(2026, 2, 13),
    )
    _add_snapshot(session, date(2026, 2, 24), [])
    session.flush()

    TrackService().track(date(2026, 2, 13))
    row = session.query(TrackResult).one()
    assert row.open_price is None and row.close_price is None
    assert row.max_return is None and row.close_return is None
    assert row.is_hit is None


def test_track_requires_target_observation_before_fetch(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.track_service.session_scope", fake_scope)

    def _boom(code, dt):
        raise AssertionError("must not fetch without target observation")

    monkeypatch.setattr("app.services.track_service.fetch_stock_daily", _boom)
    RecommendationRepository(session).save_recommendations(
        [{"stock_code": "000001", "stock_name": "test1", "rank": 1}],
        date(2025, 1, 3),
    )
    session.flush()
    assert TrackService().track(date(2025, 1, 3)) == 0
    assert session.query(TrackResult).count() == 0


def test_track_preserves_old_wrong_rows_and_query_excludes_them(session, fake_scope, monkeypatch):
    monkeypatch.setattr("app.services.track_service.session_scope", fake_scope)
    monkeypatch.setattr(
        "app.services.track_service.fetch_stock_daily",
        lambda code, dt: pd.DataFrame([{
            "date": "2025-01-06",
            "open": 10.0, "high": 11.0, "close": 10.5, "pre_close": 10.0,
        }]),
    )
    RecommendationRepository(session).save_recommendations(
        [{"stock_code": "000001", "stock_name": "test1", "rank": 1}],
        date(2025, 1, 3),
    )
    LimitUpRepository(session).save_from_dataframe(
        pd.DataFrame([{"代码": "000001", "名称": "test1"}]),
        date(2025, 1, 6),
    )
    session.add(TrackResult(
        rec_date=date(2025, 1, 3), track_date=date(2025, 1, 5),
        stock_code="000001", stock_name="old", max_return=99.0, close_return=99.0,
        is_hit=1, rec_rank=1,
    ))
    session.flush()

    TrackService().track(date(2025, 1, 3))
    TrackService().track(date(2025, 1, 3))  # 幂等重跑
    rows = session.query(TrackResult).filter_by(rec_date=date(2025, 1, 3)).all()
    assert len(rows) == 2  # 旧错日证据保留 + 新正确日一条
    old = [r for r in rows if r.track_date == date(2025, 1, 5)][0]
    assert old.max_return == 99.0

    # 错日行 id 更晚插入，也不能重新进入统计
    session.add(TrackResult(
        rec_date=date(2025, 1, 3), track_date=date(2025, 1, 7),
        stock_code="000001", stock_name="late-wrong", max_return=88.0,
        close_return=88.0, is_hit=1, rec_rank=1,
    ))
    session.flush()
    repo = TrackRepository(session)
    valid = repo.get_by_date_range(date(2025, 1, 1), date(2025, 1, 31))
    assert len(valid) == 1
    assert valid[0].track_date == date(2025, 1, 6)
    assert valid[0].max_return == 10.0

    # 只有错日行时查询不返回
    session.add(TrackResult(
        rec_date=date(2025, 1, 7), track_date=date(2025, 1, 9),
        stock_code="000002", stock_name="wrong-only", rec_rank=1,
    ))
    session.flush()
    valid2 = repo.get_by_date_range(date(2025, 1, 1), date(2025, 1, 31))
    assert [r.rec_date for r in valid2] == [date(2025, 1, 3)]


# ---------------------------------------------------------------------------
# XUE-18 T+1 开盘买入收益、可买判定与阈值配置
# ---------------------------------------------------------------------------

def _compute_one(session, monkeypatch, df, stock_code="000001", stock_name="test1"):
    monkeypatch.setattr(
        "app.services.track_service.fetch_stock_daily",
        lambda code, dt: df,
    )
    RecommendationRepository(session).save_recommendations(
        [{"stock_code": stock_code, "stock_name": stock_name, "rank": 1}],
        date(2025, 1, 3),
    )
    session.flush()
    results = TrackService()._compute_tracking(
        session.query(Recommendation).all(), date(2025, 1, 3), date(2025, 1, 6)
    )
    assert len(results) == 1
    return results[0]


def test_tracking_open_price_buyable_high_open(session, monkeypatch):
    result = _compute_one(
        session, monkeypatch,
        _daily_df(open_=10.5, high=11.0, close=10.8, pre_close=10.0, low=10.2),
    )
    assert result["max_return"] == 10.0
    assert result["close_return"] == 8.0
    assert result["is_hit"] == 0
    assert result["low_price"] == 10.2
    assert result["open_max_return"] == 4.76
    assert result["open_close_return"] == 2.86
    assert result["is_buyable"] == 1
    assert result["buyability_reason"] == "buyable"


def test_tracking_one_word_limit_up_unbuyable(session, monkeypatch):
    result = _compute_one(
        session, monkeypatch,
        _daily_df(open_=11.0, high=11.0, close=11.0, pre_close=10.0, low=11.0),
    )
    assert result["max_return"] == 10.0
    assert result["close_return"] == 10.0
    assert result["is_hit"] == 1
    assert result["is_buyable"] == 0
    assert result["buyability_reason"] == "t1_one_word_limit_up"
    assert result["open_max_return"] is None
    assert result["open_close_return"] is None


def test_tracking_limit_open_reopened_buyable(session, monkeypatch):
    result = _compute_one(
        session, monkeypatch,
        _daily_df(open_=11.0, high=11.0, close=11.0, pre_close=10.0, low=10.6),
    )
    assert result["max_return"] == 10.0
    assert result["close_return"] == 10.0
    assert result["is_hit"] == 1
    assert result["is_buyable"] == 1
    assert result["buyability_reason"] == "buyable_reopened"
    assert result["open_max_return"] == 0.0
    assert result["open_close_return"] == 0.0


def test_tracking_invalid_open_price(session, monkeypatch):
    result = _compute_one(
        session, monkeypatch,
        _daily_df(open_=0.0, high=11.0, close=10.5, pre_close=10.0, low=10.0),
    )
    assert result["max_return"] == 10.0
    assert result["close_return"] == 5.0
    assert result["is_hit"] == 0
    assert result["is_buyable"] == 0
    assert result["buyability_reason"] == "invalid_open_price"
    assert result["open_max_return"] is None
    assert result["open_close_return"] is None


def test_limit_up_thresholds_read_from_config_dict(monkeypatch):
    from app import config as app_config
    from app.services.track_service import get_limit_up_threshold

    monkeypatch.setitem(app_config.LIMIT_UP_THRESHOLDS, "main", 7.5)
    monkeypatch.setitem(app_config.LIMIT_UP_THRESHOLDS, "star_chinext", 15.0)
    monkeypatch.setitem(app_config.LIMIT_UP_THRESHOLDS, "bse", 25.0)
    monkeypatch.setitem(app_config.LIMIT_UP_THRESHOLDS, "st", 3.0)

    assert get_limit_up_threshold("600001", "平安银行") == 7.5
    assert get_limit_up_threshold("300001", "创业板") == 15.0
    assert get_limit_up_threshold("688001", "科创板") == 15.0
    assert get_limit_up_threshold("830001", "北交所") == 25.0
    assert get_limit_up_threshold("600001", "*ST测试") == 3.0


def test_init_db_upgrades_legacy_sqlite_preserving_rows(tmp_path, monkeypatch):
    import sqlite3

    from sqlalchemy import create_engine, inspect

    import app.models.database as database

    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute("""
        CREATE TABLE track_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rec_date DATE NOT NULL,
            track_date DATE NOT NULL,
            stock_code VARCHAR(16) NOT NULL,
            stock_name VARCHAR(64) NOT NULL,
            open_price FLOAT,
            high_price FLOAT,
            close_price FLOAT,
            max_return FLOAT,
            close_return FLOAT,
            is_hit INTEGER,
            rec_rank INTEGER,
            created_at DATETIME,
            CONSTRAINT uq_track_results UNIQUE (rec_date, track_date, stock_code)
        )
    """)
    conn.execute(
        "INSERT INTO track_results "
        "(rec_date, track_date, stock_code, stock_name, open_price, max_return, "
        "close_return, is_hit, rec_rank, created_at) "
        "VALUES ('2025-01-03', '2025-01-06', '000001', 'legacy', 10.0, 10.0, "
        "5.0, 0, 1, '2025-01-06 16:00:00')"
    )
    conn.commit()
    conn.close()

    tmp_engine = create_engine(f"sqlite:///{db_path}")
    try:
        monkeypatch.setattr(database, "engine", tmp_engine)
        database.init_db()

        cols = {c["name"] for c in inspect(tmp_engine).get_columns("track_results")}
        assert {
            "low_price", "open_max_return", "open_close_return",
            "is_buyable", "buyability_reason",
        } <= cols

        with tmp_engine.connect() as c:
            rows = c.exec_driver_sql(
                "SELECT stock_code, stock_name, max_return, close_return, is_hit, "
                "low_price, open_max_return, open_close_return, is_buyable, "
                "buyability_reason FROM track_results"
            ).fetchall()
        assert len(rows) == 1
        assert tuple(rows[0]) == (
            "000001", "legacy", 10.0, 5.0, 0, None, None, None, None, None,
        )

        # 幂等：再次 init_db 不报错也不丢数据
        database.init_db()
        with tmp_engine.connect() as c:
            assert c.exec_driver_sql("SELECT COUNT(*) FROM track_results").scalar() == 1
    finally:
        tmp_engine.dispose()


def test_tracking_api_summary_excludes_unbuyable_from_open_returns(
    session, fake_scope, monkeypatch
):
    import app.api.tracking as tracking_api

    monkeypatch.setattr(tracking_api, "session_scope", fake_scope)
    session.add_all([
        TrackResult(
            rec_date=date(2025, 1, 3), track_date=date(2025, 1, 6),
            stock_code="000001", stock_name="buyable-a", rec_rank=1,
            max_return=10.0, close_return=5.0, is_hit=0,
            open_max_return=4.76, open_close_return=2.86,
            is_buyable=1, buyability_reason="buyable",
        ),
        TrackResult(
            rec_date=date(2025, 1, 3), track_date=date(2025, 1, 6),
            stock_code="000002", stock_name="buyable-b", rec_rank=2,
            max_return=8.0, close_return=4.0, is_hit=0,
            open_max_return=2.0, open_close_return=1.0,
            is_buyable=1, buyability_reason="buyable_reopened",
        ),
        TrackResult(
            rec_date=date(2025, 1, 3), track_date=date(2025, 1, 6),
            stock_code="000003", stock_name="unbuyable", rec_rank=3,
            max_return=10.0, close_return=10.0, is_hit=1,
            open_max_return=None, open_close_return=None,
            is_buyable=0, buyability_reason="t1_one_word_limit_up",
        ),
    ])
    session.flush()

    summary = tracking_api.get_tracking_performance(
        start_date_str="2025-01-01", end_date_str="2025-01-31"
    )
    assert summary.total == 3
    assert summary.buyable_count == 2
    assert summary.unbuyable_count == 1
    assert summary.avg_open_max_return == 3.38
    assert summary.avg_open_close_return == 1.93
