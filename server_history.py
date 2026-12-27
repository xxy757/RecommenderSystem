"""Run on the vault host. The Go service keeps exclusive ownership of state.db."""

import argparse
import json
import os
import tempfile
from datetime import date, datetime
from pathlib import Path

import duckdb

from history_build import base_tables, collections, pool_rows, snapshots
from history_source import KINDS, SH, Source

VAULT = Path("/mnt/svc-vault")
ROOT = VAULT / "db/history"
DATABASE = ROOT / "market.duckdb"
CONFIG = {"threads": 2, "memory_limit": "1300MB"}


def archive(db, folder, prefix):
    db.execute(
        """
        INSERT INTO source_files
        SELECT ? || '/' || parse_filename(filename), content::JSON
        FROM read_text(?)
    """,
        [prefix, str(folder / "*.json")],
    )


def bootstrap(db, folder, end):
    base_tables(db, folder, end)
    collections(db, folder)
    snapshots(db, folder)
    db.execute("CREATE TABLE source_files(path VARCHAR PRIMARY KEY, payload JSON)")
    archive(db, folder, "seed")
    db.execute(
        """CREATE TABLE legacy_market AS SELECT * FROM read_json(?,
        columns={origin:'VARCHAR',trade_date:'DATE',payload:'JSON'},
        format='newline_delimited')""",
        [str(folder / "legacy.ndjson")],
    )


def read_day(src, day):
    result = {}
    for kind in KINDS:
        if not src.pool(day, kind):
            raise ValueError(f"{day} {kind} incomplete")
        rows = pool_rows(src.root, kind, day)
        if rows is None:
            raise ValueError(f"{day} {kind} invalid pagination or duplicate ticker")
        result[kind] = rows
    dragon = src.save(
        "dragon" + day, "a-share/special-data/dragon-tiger-list", date=day
    )
    if not dragon or dragon.get("trade_date") != day:
        raise ValueError(f"{day} missing dragon list")
    return result, dragon


def append_days(db, recent, src, end):
    last = db.execute("SELECT max(trade_date) FROM bars").fetchone()[0]
    if last >= end:
        return []
    dates = [
        d
        for (d,) in recent.execute(
            "SELECT trade_date FROM sessions ORDER BY 1"
        ).fetchall()
    ]
    if last not in dates or dates[-1] != end:
        raise ValueError("Daily file does not overlap history or cover requested close")
    days = [d.isoformat() for d in dates if d > last]
    records = {day: read_day(src, day) for day in days}
    ladder = src.save("ladder", "a-share/special-data/limit-up-ladder")
    if not ladder or not set(days).issubset({r["date"] for r in ladder["item"]}):
        raise ValueError("Missing ladder date")
    db.execute("BEGIN")
    try:
        for day, (pools, dragon) in records.items():
            db.execute("INSERT INTO sessions SELECT ?, max(n) + 1 FROM sessions", [day])
            for kind, rows in pools.items():
                db.execute(
                    "INSERT INTO coverage VALUES (?,?,?)", [day, kind, len(rows)]
                )
                db.execute(
                    """INSERT INTO pools
                    SELECT ?, ?, value->>'thscode', value FROM json_each(?)""",
                    [day, kind, json.dumps(rows, ensure_ascii=False)],
                )
            db.execute(
                "INSERT INTO dragons VALUES (?,?)",
                [day, json.dumps(dragon, ensure_ascii=False)],
            )
        for table in ("bars", "actions"):
            part = str(src.root / (table + ".parquet"))
            recent.table(table).write_parquet(part)
        db.execute(
            "INSERT INTO bars SELECT * FROM read_parquet(?) WHERE trade_date > ?",
            [str(src.root / "bars.parquet"), last],
        )
        db.execute(
            "INSERT INTO actions SELECT * FROM read_parquet(?) WHERE trade_date > ?",
            [str(src.root / "actions.parquet"), last],
        )
        db.execute(
            """INSERT INTO observations
            SELECT 'ladder', ?, value FROM json_each(?)""",
            [ladder["timestamp"], json.dumps(ladder["item"], ensure_ascii=False)],
        )
        archive(db, src.root, end.isoformat())
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    return days


def refresh(end=None):
    if end:
        with duckdb.connect(str(DATABASE), read_only=True) as db:
            if db.execute("SELECT max(trade_date) FROM bars").fetchone()[0] >= end:
                print("Already covered through", end)
                return
    key = next(
        line.partition("=")[2].strip()
        for line in (VAULT / "config/runtime.cfg").read_text().splitlines()
        if line.startswith("HITHINK_API_KEY=")
    )
    with (
        tempfile.TemporaryDirectory(dir=ROOT) as temp,
        duckdb.connect(config=CONFIG) as recent,
    ):
        src = Source(Path(temp), key)
        src.dump("daily-k-10d")
        src.dump("adjustment-factors")
        latest = recent.execute(
            """SELECT max((epoch_ms(date_ms::BIGINT) + INTERVAL 8 HOUR)::DATE)
            FROM read_parquet(?)""",
            [str(src.root / "daily-k-10d.parquet")],
        ).fetchone()[0]
        today = datetime.now(SH)
        end = end or latest
        if end > today.date() or (end == today.date() and today.hour < 15):
            raise ValueError("Not a completed closing day")
        base_tables(recent, src.root, end.isoformat(), "daily-k-10d")
        with duckdb.connect(str(DATABASE), config=CONFIG) as db:
            print("Added", append_days(db, recent, src, end), "latest", latest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--seed", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    if not VAULT.is_mount():
        raise SystemExit("Server vault not mounted")
    if args.seed:
        if DATABASE.exists() or not args.end:
            raise SystemExit("Seed requires an end date and an empty destination")
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            candidate = Path(temp) / "candidate.duckdb"
            with duckdb.connect(str(candidate), config=CONFIG) as db:
                bootstrap(db, ROOT / "incoming", args.end.isoformat())
            os.link(candidate, DATABASE)
    elif DATABASE.is_file():
        refresh(args.end)
    else:
        raise SystemExit("Seed the server history first")


if __name__ == "__main__":
    main()
