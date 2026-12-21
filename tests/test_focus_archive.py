import gzip
import json
import sqlite3
from datetime import date
import duckdb

from focus_archive import export, import_history, import_pools


def test_focus_files(tmp_path, monkeypatch):
    day = "2026-12-10"
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE hub_daily_bars(trade_date,stock_code,open_price,high_price,low_price,close_price,volume_shares,amount_yuan,primary key(trade_date,stock_code));
        CREATE TABLE hub_focus_ticks(trade_date,stock_code,tick_time,price,volume_lots,amount_yuan,trade_count,side,is_large_order);
        CREATE TABLE hub_focus_signals(trade_date,stock_code,reason,primary key(trade_date,stock_code));
        INSERT INTO hub_focus_ticks VALUES
            ('2026-12-10','000001','09:30:04',10.5,3,3150,1,'B',0),
            ('2026-12-10','000001','09:30:01',10,2,2000,1,'S',0);
    """)
    engine = duckdb.connect()
    file = tmp_path / "input.parquet"
    engine.execute("""COPY (SELECT '000001.SZ' thscode, 'none' adjusted,'1d' AS "interval",
        epoch_ms(timestamp '2026-12-09 16:00:00' + i * interval 1 day) date_ms,
        10 open_price,11 high_price,9 low_price,10.5 close_price,500 volume,5150 turnover
        FROM range(-25,2) t(i)) TO ? (FORMAT PARQUET)""", [str(file)])
    days = import_history(db, engine, file, date.fromisoformat(day))
    assert len(days) == 11 and str(days[0]) == day
    assert db.execute("select count(*), max(trade_date) from hub_daily_bars").fetchone() == (21, day)
    monkeypatch.setattr("focus_archive.api", lambda path, **kw: {
        "item": [{"ticker": "000001" if "break" in path else "000002"}],
        "pagination": {"pages": 1}})
    monkeypatch.setattr("focus_archive.time.sleep", lambda _: None)
    import_pools(db, days)
    assert db.execute("select count(*) from hub_focus_signals where reason='broken'").fetchone()[0] == 11
    folder = tmp_path / day
    folder.mkdir()
    for price in [10,10.5]:
        with gzip.open(folder/"books.jsonl.gz", "at") as out:
            out.write(json.dumps({"code":"000001","asks":[{"price":price}]*5,"bids":[{"price":9}]*5})+"\n")
    for _ in range(2):
        export(db, engine, tmp_path, day)
    assert engine.execute("select code, max(asks[5].price),count(*) from read_parquet(?) group by code",
                          [str(folder/"books.parquet")]).fetchone() == ("000001",10.5,2)
    assert engine.execute("select stock_code,open_price,close_price,volume_lots from read_parquet(?)",
                          [str(folder/"minutes.parquet")]).fetchone() == ("000001",10,10.5,5)
