"""Import official daily history and export observed focus data for offline analysis."""
import argparse
import csv
import hashlib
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

import history_build

SH = timezone(timedelta(hours=8))


def api(path, *, target=None, **params):
    if not Path("/mnt/svc-vault").is_mount() or (
        target is not None and not target.resolve().is_relative_to("/mnt/svc-vault/db")
    ):
        raise ValueError("Online imports require the server vault. Use history_source.py --end YYYY-MM-DD.")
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


def import_history(
    db,
    engine,
    file,
    end,
    *,
    revision="v1",
    source="hithink",
    available_at=None,
    snapshot_id=None,
):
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
    end_text = end.isoformat() if hasattr(end, "isoformat") else str(end)
    snapshot_id = snapshot_id or f"{revision}@{end_text}"
    visible = available_at or datetime.now(SH)
    history_build.ensure_schema(db)

    def entries():
        for day in days:
            trade_date = day.isoformat() if hasattr(day, "isoformat") else str(day)
            bars = []
            missing = set()
            cursor = engine.execute(
                """SELECT code,open_price,high_price,low_price,close_price,
                          volume,turnover FROM history WHERE d=? ORDER BY code""",
                [day],
            )
            while batch := cursor.fetchmany(5000):
                for code, open_price, high, low, close, volume, amount in batch:
                    for name, value in (
                        ("open_price", open_price),
                        ("high_price", high),
                        ("low_price", low),
                        ("close_price", close),
                        ("volume_shares", volume),
                        ("amount_yuan", amount),
                    ):
                        if value is None:
                            missing.add(name)
                    bars.append(
                        [
                            str(code),
                            open_price,
                            high,
                            low,
                            close,
                            volume,
                            amount,
                        ]
                    )
            payload = {"bars": bars}
            if missing:
                payload["missing_fields"] = sorted(missing)
            yield {
                "dataset": "daily_bars",
                "trade_date": trade_date,
                "snapshot_id": snapshot_id,
                "source": source,
                "available_at": visible,
                "quality": "partial" if missing else "complete",
                "payload": payload,
            }

    history_build.publish_snapshots(db, entries())
    print(f"Imported {len(days)}/{depth} sessions through {days[0]}")
    return days[:hold+1]


def import_pools(
    db,
    days,
    *,
    revision="v1",
    source="hithink",
    available_at=None,
    snapshot_id=None,
):
    days = list(days)
    if not days:
        return
    end_day = max(days)
    end_text = end_day.isoformat() if hasattr(end_day, "isoformat") else str(end_day)
    snapshot_id = snapshot_id or f"{revision}@{end_text}"
    visible = available_at or datetime.now(SH)
    history_build.ensure_schema(db)
    staged = []
    failures = []
    for day in days:
        trade_date = day.isoformat() if hasattr(day, "isoformat") else str(day)
        stamp = int(datetime.combine(day, datetime.min.time(), SH).timestamp()*1000)
        for pool, dataset, reason in [
            ("limit-up", "limit_up", "limit_up"),
            ("limit-break", "broken", "broken"),
        ]:
            page = 1
            codes = []
            try:
                while True:
                    data = api(
                        f"a-share/special-data/{pool}-pool",
                        date_ms=stamp,
                        page=page,
                        size=200,
                    )
                    for row in data["item"]:
                        ticker = row.get("ticker") if isinstance(row, dict) else None
                        if not (
                            isinstance(ticker, str)
                            and len(ticker) == 6
                            and ticker.isdigit()
                        ):
                            raise ValueError(f"missing or invalid ticker in {pool}: {ticker!r}")
                        codes.append(ticker)
                    if page >= data["pagination"]["pages"]:
                        break
                    page += 1
            except Exception as exc:
                failures.append(
                    {
                        "dataset": dataset,
                        "trade_date": trade_date,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
            else:
                staged.append(
                    {
                        "dataset": dataset,
                        "trade_date": trade_date,
                        "snapshot_id": snapshot_id,
                        "source": source,
                        "available_at": visible,
                        "quality": "complete",
                        "payload": {"codes": codes},
                    }
                )
            time.sleep(1)
    if failures:
        failed_entries = []
        for failure in failures:
            digest = hashlib.sha1(failure["error"].encode("utf-8")).hexdigest()[:8]
            failed_entries.append(
                {
                    "dataset": failure["dataset"],
                    "trade_date": failure["trade_date"],
                    "snapshot_id": f"{snapshot_id}:failed:{failure['dataset']}:{digest}",
                    "source": source,
                    "available_at": visible,
                    "quality": "failed",
                    "payload": {"codes": [], "error": failure["error"]},
                }
            )
        history_build.publish_snapshots(db, failed_entries)
        raise RuntimeError(
            "focus pool import failed: "
            + "; ".join(f"{f['trade_date']}/{f['dataset']}" for f in failures)
        )
    history_build.publish_snapshots(db, staged)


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
    parser.add_argument("--revision", default="v1")
    parser.add_argument("--source", default="hithink")
    args = parser.parse_args()
    root = args.db.parent / "focus"
    with sqlite3.connect(args.db.resolve().as_uri()+"?mode=rw", uri=True) as db, duckdb.connect(
        config={"threads": 2, "memory_limit": "384MB"}
    ) as engine:
        if args.bootstrap:
            link = api("dump/market-dumps/daily-k/download-url", target=args.db)["presigned_url"]
            with tempfile.TemporaryDirectory() as work:
                file = Path(work) / "daily.parquet"
                with urlopen(link, timeout=180) as src, file.open("wb") as dest:
                    shutil.copyfileobj(src, dest)
                days = import_history(
                    db, engine, file, args.date,
                    revision=args.revision, source=args.source,
                )
            import_pools(db, days, revision=args.revision, source=args.source)
        elif args.history:
            import_history(
                db, engine, args.history, args.date,
                revision=args.revision, source=args.source,
            )
        else:
            export(db, engine, root, args.date.isoformat())


if __name__ == "__main__":
    main()
