import json
import sqlite3
from datetime import date, timedelta

import duckdb

from history_build import bars, pool_rows, replay, sync
from history_source import midnight


def test_history_replay(tmp_path):
    db = duckdb.connect()
    start = date(2026, 1, 1)
    days = [(start + timedelta(days=i)).isoformat() for i in range(18)]
    db.execute(
        "create table daily(date_ms bigint,thscode varchar, open_price double,high_price double,low_price double,close_price double, volume int, turnover double, adjusted varchar,interval varchar)"
    )
    for i, d in enumerate(days):
        for code in ["000001.SZ", "000002.SZ"]:
            if code == "000002.SZ" and i == 3:
                continue
            price = 11 if i < 5 else (6 if code == "000001.SZ" else 14)
            db.execute(
                "insert into daily values(?,?,?,?,?,?,100,600,'none','1d')",
                [midnight(d), code, price, price, price, price],
            )
    db.execute("copy daily to ? (format parquet)", [str(tmp_path / "daily-k.parquet")])
    db.execute("""create table acts(thscode varchar,ex_date_ms bigint,dividend_per_share double,
        per_share_bonus double,allotment_ratio double,allotment_price double)""")
    for i in [5, 18]:
        db.execute(
            "insert into acts values('000001.SZ',?,1,1,0,0)",
            [midnight((start + timedelta(days=i)).isoformat())],
        )
    db.execute(
        "copy acts to ? (format parquet)",
        [str(tmp_path / "adjustment-factors.parquet")],
    )
    bars(db, tmp_path, days[-1])
    assert db.execute("select count(*) from actions").fetchone() == (1,)
    assert db.execute(
        "select round(pct5,6) from returns where n=6 order by thscode"
    ).fetchall() == [(20,), (None,)]
    db.execute("""create table pools(trade_date date,kind varchar,detail json);
       create table coverage as select trade_date,kind from sessions, (values ('limit-up'),('limit-break')) t(kind);
       insert into pools values ('2026-01-01','limit-up','{"ticker":"000001"}'),
           ('2026-01-01','limit-break','{"ticker":"000003"}')""")
    replay(db)
    assert db.execute(
        "select min(n),max(n),count(*) from members where ticker='000003'"
    ).fetchone() == (1, 11, 11)
    assert db.execute("select count(*) from replay where pool_window").fetchone() == (
        8,
    )
    assert db.execute(
        "select count(*) from members where last_trigger_date>trade_date"
    ).fetchone() == (0,)
    for _ in range(2):
        sync(db, tmp_path / "local.db")
    with sqlite3.connect(tmp_path / "local.db") as con:
        assert con.execute("select count(*) from hub_daily_bars").fetchone() == (35,)
        assert con.execute("select count(*) from hub_adjustments").fetchone() == (1,)
        assert con.execute("select count(*) from hub_focus_signals").fetchone() == (2,)


def test_missing_page_and_missing_thscode(tmp_path):
    first = {
        "pagination": {"total": 2, "pages": 2, "page": 1},
        "item": [{"ticker": "000001", "thscode": None}],
    }
    (tmp_path / "limit-up2026-12-01.json").write_text(json.dumps(first))
    assert pool_rows(tmp_path, "limit-up", "2026-12-01") is None
    second = {
        "pagination": {"total": 2, "pages": 2, "page": 2},
        "item": [{"ticker": "000002", "thscode": None}],
    }
    (tmp_path / "limit-up2026-12-01.2.json").write_text(json.dumps(second))
    assert len(pool_rows(tmp_path, "limit-up", "2026-12-01")) == 2
