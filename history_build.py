"""Offline market history, point-in-time signals and a bounded SQLite hand-off."""

import argparse
import json
import sqlite3
from datetime import date, datetime
from pathlib import Path

import duckdb

from history_source import KINDS, ROOT, SH, midnight


def bars(db, root, end):
    # All dates below are Shanghai session dates. Preserve the original files untouched.
    db.execute(
        """
        CREATE OR REPLACE TABLE bars AS
        SELECT (epoch_ms(date_ms::BIGINT)+INTERVAL 8 HOUR)::DATE AS trade_date,
               thscode, open_price, high_price, low_price, close_price, volume, turnover
        FROM read_parquet(?) WHERE date_ms<=? AND adjusted='none' AND "interval"='1d'
    """,
        [str(root / "daily-k.parquet"), midnight(end)],
    )
    bad = db.execute("""SELECT count(*)-count(DISTINCT (trade_date,thscode)),
        count(*) FILTER (WHERE close_price IS NULL OR close_price<=0 OR high_price<low_price)
        FROM bars""").fetchone()
    if db.execute("SELECT max(trade_date) FROM bars").fetchone()[
        0
    ] != date.fromisoformat(end):
        raise ValueError("End must be a completed trading date in the daily file")
    if bad != (0, 0):
        raise ValueError(f"Duplicate or invalid bars: {bad}")
    db.execute("""
        CREATE OR REPLACE TABLE sessions AS
        SELECT DISTINCT trade_date, dense_rank() OVER (ORDER BY trade_date)::INTEGER AS n
        FROM (SELECT DISTINCT trade_date FROM bars)
    """)
    db.execute(
        """
        CREATE OR REPLACE TABLE actions AS
        SELECT (epoch_ms(ex_date_ms::BIGINT)+INTERVAL 8 HOUR)::DATE AS trade_date, thscode,
          sum(dividend_per_share) AS dividend, sum(per_share_bonus+allotment_ratio) AS new_shares,
          sum(allotment_ratio*allotment_price) AS payment
        FROM (SELECT DISTINCT * FROM read_parquet(?) WHERE ex_date_ms<=?)
        GROUP BY ALL
    """,
        [str(root / "adjustment-factors.parquet"), midnight(end)],
    )
    db.execute("""
        CREATE OR REPLACE TABLE returns AS
        WITH prices AS (
            SELECT trade_date,n,thscode,close_price,lag(close_price) OVER w AS prev,
                   lag(n) OVER w AS prev_n
            FROM bars JOIN sessions USING (trade_date)
            WINDOW w AS (PARTITION BY thscode ORDER BY n)
        ), daily AS (
            SELECT p.*, (prev-coalesce(dividend,0)+coalesce(payment,0))/
                         (1+coalesce(new_shares,0)) AS base
            FROM prices p LEFT JOIN actions USING (trade_date,thscode)
        ), valid AS (
            SELECT *, CASE WHEN n=prev_n+1 AND base>0 THEN close_price/base END AS factor
            FROM daily
        )
        SELECT trade_date,n,thscode,base,factor,
          CASE WHEN count(factor) OVER w5=5 THEN (product(factor) OVER w5-1)*100 END AS pct5,
          CASE WHEN count(factor) OVER w10=10 THEN (product(factor) OVER w10-1)*100 END AS pct10
        FROM valid
        WINDOW w5 AS (PARTITION BY thscode ORDER BY n ROWS BETWEEN 4 PRECEDING AND CURRENT ROW),
               w10 AS (PARTITION BY thscode ORDER BY n ROWS BETWEEN 9 PRECEDING AND CURRENT ROW)
    """)


def get_json(path):
    return json.loads(path.read_text())


def pool_rows(root, kind, day):
    file = root / f"{kind}{day}.json"
    if not file.exists():
        return None
    data = get_json(file)
    meta = data["pagination"]
    items = data["item"]
    for page in range(2, meta["pages"] + 1):
        file = root / f"{kind}{day}.{page}.json"
        if not file.exists():
            return None
        part = get_json(file)
        if (
            part["pagination"]["page"] != page
            or part["pagination"]["total"] != meta["total"]
        ):
            return None
        items.extend(part["item"])
    if len(items) != meta["total"] or len({r["ticker"] for r in items}) != len(items):
        return None
    return items


def collections(db, root):
    days = [
        str(r[0])
        for r in db.execute("SELECT trade_date FROM sessions ORDER BY n").fetchall()
    ]
    # Nested fields, including as-published reasons, are left intact in the JSON payload.
    db.execute("""CREATE OR REPLACE TABLE coverage(trade_date DATE, kind VARCHAR, records INTEGER);
        CREATE OR REPLACE TABLE pools(trade_date DATE,kind VARCHAR,thscode VARCHAR,detail JSON);
        CREATE OR REPLACE TABLE dragons(trade_date DATE, detail JSON);
        CREATE OR REPLACE TABLE sectors(as_of DATE,kind VARCHAR,sector VARCHAR,
                          sector_name VARCHAR,thscode VARCHAR);
        """)
    db.execute(
        """CREATE OR REPLACE TABLE tickers AS
        SELECT unnest(item,recursive:=true) FROM read_json_auto(?)""",
        [str(root / "tickers.json")],
    )
    folder = root / "normalized"
    folder.mkdir(exist_ok=True)
    cover = []
    with (folder / "pools.jsonl").open("w") as stream:
        for day in days:
            for kind in KINDS:
                rows = pool_rows(root, kind, day)
                if rows is None:
                    continue
                cover.append((day, kind, len(rows)))
                for row in rows:
                    print(
                        json.dumps(
                            {
                                "trade_date": day,
                                "kind": kind,
                                "thscode": row["thscode"],
                                "detail": row,
                            },
                            ensure_ascii=False,
                        ),
                        file=stream,
                    )
            path = root / f"dragon{day}.json"
            if path.exists():
                value = get_json(path)
                if value["trade_date"] == day:
                    db.execute(
                        "INSERT INTO dragons VALUES (?,?)",
                        [day, json.dumps(value, ensure_ascii=False)],
                    )
    if cover:
        db.executemany("INSERT INTO coverage VALUES (?,?,?)", cover)
    if (folder / "pools.jsonl").stat().st_size:
        db.execute(
            """INSERT INTO pools SELECT * FROM read_json(?,format='newline_delimited',
            columns={trade_date:'DATE',kind:'VARCHAR',thscode:'VARCHAR',detail:'JSON'})""",
            [str(folder / "pools.jsonl")],
        )
    with (folder / "sectors.jsonl").open("w") as stream:
        for kind in ["industry", "cn_concept"]:
            for sector in get_json(root / (kind + ".json"))["item"]:
                path = root / ("members-" + sector["thscode"] + ".json")
                if not path.exists():
                    continue
                data = get_json(path)
                day = (
                    datetime.fromtimestamp(data["timestamp"] / 1000, SH)
                    .date()
                    .isoformat()
                )
                for row in data["item"]:
                    print(
                        json.dumps(
                            {
                                "as_of": day,
                                "kind": kind,
                                "sector": sector["thscode"],
                                "sector_name": sector["name"],
                                "thscode": row["thscode"],
                            },
                            ensure_ascii=False,
                        ),
                        file=stream,
                    )
    if (folder / "sectors.jsonl").stat().st_size:
        db.execute(
            "INSERT INTO sectors SELECT * FROM read_json_auto(?)",
            [str(folder / "sectors.jsonl")],
        )


def snapshots(db, root):
    # Keep observation timestamps separate from historical sessions and strategy inputs.
    db.execute("""CREATE OR REPLACE TABLE observations (
        source VARCHAR, observed_ms BIGINT, item JSON)""")
    for tag, pattern in [
        ("auction", "auction-20*.json"),
        ("auction_signal", "auction-opp*.json"),
        ("snapshot", "snapshot*.json"),
        ("ladder", "ladder.json"),
    ]:
        for file in sorted(root.glob(pattern)):
            db.execute(
                """INSERT INTO observations
                SELECT ?, (j->>'timestamp')::BIGINT, unnest(from_json(j->'item','["JSON"]'))
                FROM (SELECT json AS j FROM read_json_objects(?))""",
                [tag, str(file)],
            )


def replay(db):
    db.execute("""
        CREATE OR REPLACE TABLE signals AS
        WITH hits AS (
          SELECT trade_date,n,detail->>'ticker' AS ticker,kind AS reason FROM pools JOIN sessions USING(trade_date)
          WHERE kind IN ('limit-up','limit-break')
          UNION ALL
          SELECT trade_date,n,split_part(thscode,'.',1),CASE WHEN pct5>=20-1e-9 THEN 'gain_5d' ELSE 'gain_10d' END
          FROM returns WHERE pct5>=20-1e-9 OR pct10>=30-1e-9
        )
        SELECT trade_date,n,ticker,first(reason ORDER BY starts_with(reason,'gain'),reason) reason
        FROM hits GROUP BY ALL;

        CREATE OR REPLACE TABLE members AS
        WITH spans AS (
           SELECT *, lead(n,1,n+11) OVER (PARTITION BY ticker ORDER BY n) next_n FROM signals
        )
        SELECT s.n,s.trade_date,t.ticker,t.trade_date AS last_trigger_date,t.reason,
               t.n+10-s.n AS remaining
        FROM spans t, LATERAL range(t.n,least(t.n+11,t.next_n)) i(k)
        JOIN sessions s ON s.n=i.k;

        CREATE OR REPLACE TABLE replay AS
        WITH flags AS (
            SELECT n,trade_date,count(kind)=2 AS covered
            FROM sessions LEFT JOIN coverage USING(trade_date)
            WHERE kind IS NULL OR kind IN ('limit-up','limit-break')
            GROUP BY ALL
        ), days AS (
            SELECT s.n,s.trade_date,
                   count(*) FILTER (WHERE f.covered) OVER (ORDER BY s.n ROWS BETWEEN 10 PRECEDING AND CURRENT ROW)=11 AS pool_window
            FROM sessions s LEFT JOIN flags f USING(n)
        ), counts AS (
            SELECT n,count(*) AS active,count(*) FILTER (WHERE last_trigger_date=trade_date) AS hits,
                   count(*) FILTER (WHERE is_new) AS added FROM (
               SELECT *, lag(n,1,-1) OVER (PARTITION BY ticker ORDER BY n)<>n-1 AS is_new FROM members
            ) GROUP BY n
        ), stats AS (
            SELECT d.*,coalesce(active,0) active,coalesce(added,0) added,
                   coalesce(hits-added,0) AS renewed FROM days d LEFT JOIN counts USING(n)
        )
        SELECT *,lag(active,1,0) OVER (ORDER BY n)+added-active AS exited
        FROM stats ORDER BY n
    """)


def sync(db, target, depth=21):
    """Only push recent bars and dated observations to the hub, never model outputs."""
    first = db.execute(
        "SELECT min(trade_date) FROM (SELECT trade_date FROM sessions ORDER BY n DESC LIMIT ?)",
        [depth],
    ).fetchone()[0]
    schema = Path(__file__).parent / "server-go/internal/store/history.sql"
    with sqlite3.connect(target, timeout=15) as dest:
        dest.executescript(schema.read_text())
        statements = [
            (
                "INSERT OR REPLACE INTO hub_daily_bars VALUES(?,?,?,?,?,?,?,?)",
                """
                SELECT trade_date,split_part(thscode,'.',1),open_price,high_price,low_price,
                close_price,volume::BIGINT,turnover FROM bars WHERE trade_date>=?""",
            ),
            (
                "INSERT OR REPLACE INTO hub_adjustments VALUES(?,?,?,?,?)",
                """
                SELECT trade_date,split_part(thscode,'.',1),dividend,new_shares,payment
                FROM actions WHERE trade_date>=?""",
            ),
            (
                "INSERT OR IGNORE INTO hub_focus_signals VALUES(?,?,?)",
                """
                SELECT trade_date,detail->>'ticker',CASE kind WHEN 'limit-up' THEN 'limit_up' ELSE 'broken' END
                FROM pools WHERE trade_date>=? AND kind IN ('limit-up','limit-break')""",
            ),
        ]
        for insert, select in statements:
            rows = db.execute(select, [first])
            while batch := rows.fetchmany(5000):
                dest.executemany(
                    insert, ((day.isoformat(), *values) for day, *values in batch)
                )


def build(root, end, target=None):
    with duckdb.connect(
        str(root / "market.duckdb"), config={"threads": 4, "memory_limit": "2500MB"}
    ) as db:
        db.execute("BEGIN")
        bars(db, root, end)
        collections(db, root)
        snapshots(db, root)
        replay(db)
        db.execute("COMMIT")
        for table, ext in [
            ("replay", "csv"),
            ("members", "parquet"),
            ("signals", "parquet"),
        ]:
            fmt = "CSV, HEADER" if ext == "csv" else "PARQUET, COMPRESSION ZSTD"
            db.execute(
                f"COPY (SELECT * FROM {table} ORDER BY n) TO ? (FORMAT {fmt})",
                [str(root / f"{table}.{ext}")],
            )
        if target:
            sync(db, target)
        print(
            db.execute("""SELECT pool_window,count(*),min(trade_date),max(trade_date),
                 round(avg(active),1),median(active),quantile_disc(active,0.95),max(active)
                 FROM replay GROUP BY ALL""").fetchall()
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument(
        "--sync-db",
        type=Path,
        help="Explicitly write the recent monitoring window to SQLite",
    )
    args = parser.parse_args()
    build(ROOT, args.end.isoformat(), args.sync_db)
