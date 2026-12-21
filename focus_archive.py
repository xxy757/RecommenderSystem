"""Import official daily history and export observed focus data for offline analysis."""
import argparse
import csv
import json
import os
import shutil
import sqlite3
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import duckdb
from dotenv import load_dotenv

SH = timezone(timedelta(hours=8))


def api(path, **params):
    key = os.environ.get("HITHINK_API_KEY")
    if not key:
        raise ValueError("HITHINK_API_KEY is required for online import")
    url = "https://fuyao.aicubes.cn/api/" + path
    if params:
        url += "?" + urlencode(params)
    with urlopen(Request(url, headers={"X-api-key": key}), timeout=40) as response:
        result = json.load(response)
    if result["code"] != 0:
        raise RuntimeError(f"HiThink {path} code={result['code']}")
    return result["data"]


def import_history(db, engine, file, end):
    hold = int(os.getenv("HUB_FOCUS_DAYS", "10"))
    depth = hold + max(10, int(os.getenv("HUB_SHORT_DAYS", "5")),
                       int(os.getenv("HUB_LONG_DAYS", "10"))) + 1
    engine.execute("""
        CREATE OR REPLACE TEMP TABLE history AS
        WITH bars AS (
            SELECT CAST(epoch_ms(date_ms::BIGINT) + INTERVAL 8 HOUR AS DATE) AS d,
                   split_part(thscode,'.',1) AS code, open_price::DOUBLE AS open_price, high_price::DOUBLE AS high_price,
                   low_price::DOUBLE AS low_price, close_price::DOUBLE AS close_price,
                   volume::BIGINT AS volume, turnover::DOUBLE AS turnover
            FROM read_parquet(?) WHERE adjusted='none' AND "interval"='1d'
              AND close_price>0 AND date_ms<=?
        )
        SELECT * FROM bars WHERE d IN (SELECT DISTINCT d FROM bars ORDER BY d DESC LIMIT ?)
    """, [str(file), int(datetime.combine(end, datetime.min.time(), SH).timestamp()*1000), depth])
    days = [r[0] for r in engine.execute("SELECT DISTINCT d FROM history ORDER BY d DESC").fetchall()]
    if not days:
        raise ValueError("No eligible daily bars")
    with db:
        rows = engine.execute("SELECT * FROM history")
        while batch := rows.fetchmany(5000):
            db.executemany("INSERT OR REPLACE INTO hub_daily_bars VALUES(?,?,?,?,?,?,?,?)",
                           ((d.isoformat(), *rest) for d, *rest in batch))
    print(f"Imported {len(days)}/{depth} sessions through {days[0]}")
    return days[:hold+1]


def import_pools(db, days):
    for d in days:
        stamp = int(datetime.combine(d, datetime.min.time(), SH).timestamp()*1000)
        for pool, reason in [("limit-up", "limit_up"), ("limit-break", "broken")]:
            page = 1
            records = []
            while True:
                data = api(f"a-share/special-data/{pool}-pool", date_ms=stamp, page=page, size=200)
                records.extend((d.isoformat(), row["ticker"], reason) for row in data["item"])
                if page >= data["pagination"]["pages"]:
                    break
                page += 1
            with db:
                db.executemany("INSERT OR IGNORE INTO hub_focus_signals VALUES(?,?,?)", records)
            time.sleep(1)


def export(db, engine, root, day):
    folder = root / day
    folder.mkdir(parents=True, exist_ok=True)

    def save(name, select):
        tmp = folder / (name + ".parquet.tmp")
        engine.execute(f"COPY ({select}) TO ? (FORMAT PARQUET, COMPRESSION ZSTD)", [str(tmp)])
        tmp.replace(folder / (name + ".parquet"))

    books = folder / "books.jsonl.gz"
    if books.exists():
        engine.read_json(str(books), format="newline_delimited", compression="gzip",
                         maximum_depth=5).create_view("snapshots", replace=True)
        save("books", "SELECT * FROM snapshots")

    # Stream from SQLite without downloading DuckDB extensions or loading an entire day in RAM.
    for table, name in [("hub_daily_bars", "daily"), ("hub_focus_ticks", "ticks")]:
        rows = db.execute(f"SELECT * FROM {table} WHERE trade_date=? ORDER BY rowid", (day,))
        first = rows.fetchone()
        if not first:
            continue
        with tempfile.TemporaryDirectory(dir=folder) as work:
            file = Path(work) / "data.csv"
            with file.open("w", newline="") as output:
                writer = csv.writer(output)
                writer.writerow([c[0] for c in rows.description])
                writer.writerow(first)
                writer.writerows(rows)
            types = {"stock_code": "VARCHAR", "amount_yuan": "DOUBLE"}
            if name == "ticks":
                types.update(price="DOUBLE", tick_time="VARCHAR")
            else:
                types.update({field + "_price": "DOUBLE" for field in ("open", "high", "low", "close")})
            engine.read_csv(str(file), header=True, dtype=types).create_view("observations", replace=True)
            save(name, "SELECT * FROM observations")
            if name == "ticks":
                save("minutes", """
                    SELECT trade_date, stock_code, left(tick_time::VARCHAR,5) AS minute_of_day,
                           first(price ORDER BY tick_time,seq) AS open_price, max(price) AS high_price,
                           min(price) AS low_price,last(price ORDER BY tick_time,seq) AS close_price,
                           sum(volume_lots) AS volume_lots, sum(amount_yuan) AS amount_yuan
                    FROM (SELECT *,row_number() OVER () seq FROM observations)
                    GROUP BY ALL
                """)
    print(f"Focus archive {day}: {sorted(p.name for p in folder.glob('*.parquet'))}")


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    parser.add_argument("--db", type=Path, default=os.getenv("HUB_DB_PATH") or os.getenv(
        "SQLITE_PATH", "data/stock_advisor.db"))
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--history", type=Path, help="HiThink daily-k Parquet file")
    group.add_argument("--bootstrap", action="store_true", help="Download daily-k and recent pools")
    args = parser.parse_args()
    root = args.db.parent / "focus"
    with sqlite3.connect(args.db.resolve().as_uri()+"?mode=rw", uri=True) as db, duckdb.connect(
        config={"threads": 2, "memory_limit": "384MB"}
    ) as engine:
        if args.bootstrap:
            link = api("dump/market-dumps/daily-k/download-url")["presigned_url"]
            with tempfile.TemporaryDirectory() as work:
                file = Path(work) / "daily.parquet"
                with urlopen(link, timeout=180) as src, file.open("wb") as dest:
                    shutil.copyfileobj(src, dest)
                days = import_history(db, engine, file, args.date)
            import_pools(db, days)
        elif args.history:
            import_history(db, engine, args.history, args.date)
        else:
            export(db, engine, root, args.date.isoformat())


if __name__ == "__main__":
    main()
