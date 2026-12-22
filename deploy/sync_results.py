"""Publish only display columns. Optionally seed missing rolling inputs once."""
import argparse
import gzip
import json
import os
from pathlib import Path
import shlex
import sqlite3
import subprocess

RESULTS = {
    "recommendations": "trade_date stock_code stock_name reason risk model_prob rank",
    "model_predictions": "trade_date stock_code stock_name limit_up_prob model_version",
    "track_results": ("rec_date track_date stock_code stock_name open_price high_price low_price "
                      "close_price max_return close_return is_hit rec_rank open_max_return "
                      "open_close_return is_buyable buyability_reason"),
    "backtest_daily": ("rec_date track_date strategy cost_bps total_count buyable_count "
                       "unbuyable_count hit_count evaluated_hit_count daily_return gross_daily_return nav drawdown"),
}


def snapshot(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.execute("BEGIN")
    data = {}
    try:
        for table, names in RESULTS.items():
            columns = names.split()
            rows = db.execute(f"SELECT {','.join(columns)} FROM {table}").fetchall()
            if not rows:
                raise ValueError(f"Empty result table: {table}")
            data[table] = [columns, rows]
    finally:
        db.close()
    return data


def seed(path):
    import duckdb
    with duckdb.connect(str(path), read_only=True) as db:
        days = db.execute("SELECT DISTINCT trade_date FROM bars ORDER BY 1 DESC LIMIT 25").fetchall()
        if len(days) != 25:
            raise ValueError("Need 25 sessions")
        start, end = days[-1][0], days[0][0]
        sql = {
            "hub_daily_bars": """SELECT trade_date, left(thscode,6) stock_code, open_price, high_price,
                low_price, close_price, volume::BIGINT volume_shares, turnover amount_yuan FROM bars""",
            "hub_adjustments": """SELECT trade_date, left(thscode,6) stock_code, dividend, new_shares,
                payment FROM actions""",
            "hub_focus_signals": """SELECT trade_date, ticker stock_code,
                CASE WHEN reason IN ('limit-up','limit_up') THEN 'limit_up' ELSE 'broken' END reason
                FROM (SELECT * FROM signals WHERE reason IN ('limit-up','limit_up','limit-break','broken'))""",
        }
        data = {}
        for name, query in sql.items():
            cur = db.execute(query + " WHERE trade_date BETWEEN ? AND ?", [start, end])
            data[name] = [[x[0] for x in cur.description], cur.fetchall()]
        print("History", start, end)
        return data


# Run only SQLite import operations over SSH. Values are always bound parameters.
IMPORT = """
import gzip, json, os, sqlite3, sys, time
os.umask(0o077)
data = json.loads(gzip.decompress(sys.stdin.buffer.read()))
db = sqlite3.connect('file:db/state.db?mode=rw', uri=True, timeout=15)
backup = 'backups/pre-sync-' + str(time.time_ns()) + '.db'
with sqlite3.connect(backup) as dest:
    db.backup(dest)
print('Backup', backup)
with db:
    db.execute('BEGIN IMMEDIATE')
    for table, (columns, rows) in data.items():
        names = ','.join(columns)
        marks = ','.join('?' for _ in columns)
        if table.startswith('hub_'):
            suffix = ' ON CONFLICT(trade_date,stock_code) DO NOTHING'
        else:
            db.execute(f'CREATE TABLE IF NOT EXISTS {table} ({names})')
            db.execute(f'DELETE FROM {table}')
            suffix = ''
        db.executemany(f'INSERT INTO {table} ({names}) VALUES ({marks})' + suffix, rows)
        print(table, db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0])
print('Committed')
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/stock_advisor.db"))
    parser.add_argument("--seed-history", type=Path, metavar="MARKET_DUCKDB")
    args = parser.parse_args()
    data = snapshot(args.db)
    if args.seed_history:
        data.update(seed(args.seed_history))
    payload = gzip.compress(json.dumps(data, default=str, allow_nan=False).encode(), compresslevel=3)
    cmd = "cd /mnt/svc-vault && mountpoint -q . && python3 -c " + shlex.quote(IMPORT)
    subprocess.run(["ssh", os.environ.get("DEPLOY_HOST", "voice-screen"), cmd], input=payload, check=True)
