"""Offline market history, point-in-time signals and a bounded SQLite hand-off."""

import argparse
import hashlib
import json
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

import duckdb

from history_source import (
    KINDS,
    ROOT,
    SH,
    batch_dir,
    dump_file,
    is_batch_dir,
    midnight,
    pool_file,
    saved_file,
)


def bars(db, root, end):
    # All dates below are Shanghai session dates. Preserve the original files untouched.
    db.execute(
        """
        CREATE OR REPLACE TABLE bars AS
        SELECT (epoch_ms(date_ms::BIGINT)+INTERVAL 8 HOUR)::DATE AS trade_date,
               thscode, open_price, high_price, low_price, close_price, volume, turnover
        FROM read_parquet(?) WHERE date_ms<=? AND adjusted='none' AND "interval"='1d'
    """,
        [str(dump_file(root, "daily-k")), midnight(end)],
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
        [str(dump_file(root, "adjustment-factors")), midnight(end)],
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
    root = Path(root)
    file = pool_file(root, kind, day, 1)
    if not file.exists():
        return None
    data = get_json(file)
    meta = data["pagination"]
    items = data["item"]
    for page in range(2, meta["pages"] + 1):
        file = pool_file(root, kind, day, page)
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


def collections(db, root, out_root=None):
    root = Path(root)
    out_root = Path(out_root) if out_root is not None else root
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
        [
            str(
                saved_file(
                    root,
                    "tickers",
                    "meta/tickers/list",
                    "json",
                    asset_type="a-share",
                    limit=10000,
                )
            )
        ],
    )
    folder = out_root / "normalized"
    folder.mkdir(exist_ok=True, parents=True)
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
            path = saved_file(
                root,
                f"dragon{day}",
                "a-share/special-data/dragon-tiger-list",
                "json",
                date=day,
            )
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
            catalog = saved_file(
                root,
                kind,
                "a-share-index/catalog/ths-index-list",
                "json",
                tag=kind,
            )
            for sector in get_json(catalog)["item"]:
                path = saved_file(
                    root,
                    "members-" + sector["thscode"],
                    "a-share-index/constituents/ths-stock-list",
                    "json",
                    thscode=sector["thscode"],
                )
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


SNAPSHOT_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS hub_daily_bars (
    trade_date TEXT NOT NULL, stock_code TEXT NOT NULL, open_price REAL, high_price REAL,
    low_price REAL, close_price REAL NOT NULL, volume_shares INTEGER, amount_yuan REAL,
    PRIMARY KEY(trade_date,stock_code)
)""",
    """CREATE TABLE IF NOT EXISTS hub_focus_signals (
    trade_date TEXT NOT NULL, stock_code TEXT NOT NULL, reason TEXT NOT NULL,
    PRIMARY KEY(trade_date,stock_code)
)""",
    """CREATE TABLE IF NOT EXISTS hub_adjustments (
    trade_date TEXT NOT NULL, stock_code TEXT NOT NULL,
    dividend REAL NOT NULL, new_shares REAL NOT NULL, payment REAL NOT NULL,
    PRIMARY KEY(trade_date,stock_code)
)""",
    """CREATE TABLE IF NOT EXISTS hub_snapshots (
    dataset TEXT NOT NULL, trade_date TEXT NOT NULL, snapshot_id TEXT NOT NULL,
    source TEXT NOT NULL, available_at TEXT NOT NULL, quality TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY(dataset,trade_date,snapshot_id)
)""",
    """CREATE TABLE IF NOT EXISTS hub_current (
    dataset TEXT NOT NULL, trade_date TEXT NOT NULL, snapshot_id TEXT NOT NULL,
    PRIMARY KEY(dataset,trade_date)
)""",
)

POOL_DATASETS = {
    "limit-up": "limit_up",
    "limit-break": "broken",
    "limit-down": "limit_down",
}
QUALITIES = ("complete", "partial", "failed")
_SAVEPOINT_COUNTER = [0]


def ensure_schema(conn):
    """Create publication/projection tables without altering existing ones."""
    for statement in SNAPSHOT_SCHEMA:
        conn.execute(statement)


@contextmanager
def atomic(conn):
    """Nested savepoint so multi-dataset publication is all-or-nothing."""
    _SAVEPOINT_COUNTER[0] += 1
    name = f"history_publish_{_SAVEPOINT_COUNTER[0]}"
    conn.execute(f"SAVEPOINT {name}")
    try:
        yield
    except BaseException:
        conn.execute(f"ROLLBACK TO {name}")
        conn.execute(f"RELEASE {name}")
        raise
    else:
        conn.execute(f"RELEASE {name}")


def _normalize_available_at(value):
    if value is None:
        value = datetime.now(SH)
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value)
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise ValueError("available_at must include a timezone")
    return dt.isoformat()


def _is_code(code):
    return isinstance(code, str) and len(code) == 6 and code.isdigit()


def _canonical_payload(dataset, payload, quality):
    if not isinstance(dataset, str) or not dataset:
        raise ValueError("dataset is required")
    if not isinstance(quality, str) or quality not in QUALITIES:
        raise ValueError(f"invalid quality: {quality!r}")
    if quality == "complete":
        if not isinstance(payload, dict):
            raise ValueError("complete snapshot payload must be an object")
        if dataset == "daily_bars":
            bars = payload.get("bars")
            if not isinstance(bars, list):
                raise ValueError("daily_bars payload requires a bars list")
            for row in bars:
                if not isinstance(row, (list, tuple)) or len(row) != 7:
                    raise ValueError("daily bar rows require 7 fields")
                if not _is_code(row[0]):
                    raise ValueError(f"invalid stock code: {row[0]!r}")
                if any(
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    for value in row[1:]
                ):
                    raise ValueError("daily bar numeric fields are required")
            if "adjustments" in payload:
                adjustments = payload["adjustments"]
                if not isinstance(adjustments, list):
                    raise ValueError("adjustments must be a list")
                for row in adjustments:
                    if not isinstance(row, (list, tuple)) or len(row) != 4:
                        raise ValueError("adjustment rows require 4 fields")
                    if not _is_code(row[0]):
                        raise ValueError(f"invalid stock code: {row[0]!r}")
                    if any(
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        for value in row[1:]
                    ):
                        raise ValueError("adjustment numeric fields are required")
        elif dataset in ("limit_up", "broken", "limit_down", "prev_limit_up"):
            codes = payload.get("codes")
            if not isinstance(codes, list):
                raise ValueError(f"{dataset} payload requires a codes list")
            for code in codes:
                if not _is_code(code):
                    raise ValueError(f"invalid stock code: {code!r}")
    try:
        return json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"payload is not JSON serializable: {exc}") from None


def _prepare_entry(entry, default_available_at):
    dataset = entry["dataset"]
    trade_date = str(entry["trade_date"])
    try:
        date.fromisoformat(trade_date)
    except ValueError:
        raise ValueError(f"invalid trade_date: {trade_date!r}") from None
    quality = entry.get("quality", "complete")
    payload_json = _canonical_payload(dataset, entry["payload"], quality)
    snapshot_id = str(entry["snapshot_id"])
    source = str(entry.get("source") or "hithink")
    available_at = _normalize_available_at(
        entry.get("available_at")
        if entry.get("available_at") is not None
        else default_available_at
    )
    if not snapshot_id or not source:
        raise ValueError("snapshot_id and source are required")
    return {
        "dataset": dataset,
        "trade_date": trade_date,
        "snapshot_id": snapshot_id,
        "source": source,
        "available_at": available_at,
        "quality": quality,
        "payload_json": payload_json,
    }


def _insert_snapshot(conn, row):
    existing = conn.execute(
        """SELECT source,quality,payload_json FROM hub_snapshots
        WHERE dataset=? AND trade_date=? AND snapshot_id=?""",
        [row["dataset"], row["trade_date"], row["snapshot_id"]],
    ).fetchone()
    if existing is not None:
        if tuple(existing) != (
            row["source"],
            row["quality"],
            row["payload_json"],
        ):
            raise ValueError(
                "snapshot revision is immutable: "
                f"{row['dataset']} {row['trade_date']} {row['snapshot_id']}"
            )
        status = "reused"
    else:
        conn.execute(
            """INSERT INTO hub_snapshots
            (dataset,trade_date,snapshot_id,source,available_at,quality,payload_json)
            VALUES(?,?,?,?,?,?,?)""",
            [
                row["dataset"],
                row["trade_date"],
                row["snapshot_id"],
                row["source"],
                row["available_at"],
                row["quality"],
                row["payload_json"],
            ],
        )
        status = "published"
    if status == "published" and row["quality"] == "complete":
        conn.execute(
            """INSERT OR REPLACE INTO hub_current(dataset,trade_date,snapshot_id)
            VALUES(?,?,?)""",
            [row["dataset"], row["trade_date"], row["snapshot_id"]],
        )
    return status


def _current_payload(conn, dataset, trade_date):
    row = conn.execute(
        """SELECT s.payload_json FROM hub_current c
        JOIN hub_snapshots s ON s.dataset=c.dataset
          AND s.trade_date=c.trade_date AND s.snapshot_id=c.snapshot_id
        WHERE c.dataset=? AND c.trade_date=?""",
        [dataset, trade_date],
    ).fetchone()
    return json.loads(row[0]) if row else None


def _project_date(conn, trade_date):
    """Rebuild SQLite projection for one date from the current snapshots."""
    current = dict(
        conn.execute(
            "SELECT dataset,snapshot_id FROM hub_current WHERE trade_date=?",
            [trade_date],
        ).fetchall()
    )
    if "daily_bars" in current:
        payload = _current_payload(conn, "daily_bars", trade_date)
        conn.execute("DELETE FROM hub_daily_bars WHERE trade_date=?", [trade_date])
        bars = payload.get("bars") if payload else []
        if bars:
            conn.executemany(
                """INSERT OR REPLACE INTO hub_daily_bars
                (trade_date,stock_code,open_price,high_price,low_price,close_price,
                 volume_shares,amount_yuan) VALUES(?,?,?,?,?,?,?,?)""",
                ((trade_date, *row) for row in bars),
            )
        if payload is not None and "adjustments" in payload:
            conn.execute(
                "DELETE FROM hub_adjustments WHERE trade_date=?", [trade_date]
            )
            adjustments = payload.get("adjustments") or []
            if adjustments:
                conn.executemany(
                    """INSERT OR REPLACE INTO hub_adjustments
                    (trade_date,stock_code,dividend,new_shares,payment)
                    VALUES(?,?,?,?,?)""",
                    ((trade_date, *row) for row in adjustments),
                )
    for dataset, reason in (("limit_up", "limit_up"), ("broken", "broken")):
        if dataset not in current:
            continue
        payload = _current_payload(conn, dataset, trade_date)
        # Only replace the pool this snapshot owns; an empty complete pool clears
        # that reason while other pools and unsourced intraday signals stay intact.
        conn.execute(
            "DELETE FROM hub_focus_signals WHERE trade_date=? AND reason=?",
            [trade_date, reason],
        )
        rows = [
            (trade_date, code, reason)
            for code in (payload or {}).get("codes") or []
        ]
        if rows:
            conn.executemany(
                """INSERT OR IGNORE INTO hub_focus_signals
                (trade_date,stock_code,reason) VALUES(?,?,?)""",
                rows,
            )


def _project_dates(conn, trade_dates):
    for trade_date in sorted(set(trade_dates)):
        _project_date(conn, trade_date)


def publish_snapshots(conn, entries):
    """Atomically publish an iterable of snapshot records and refresh projection."""
    ensure_schema(conn)
    default_available_at = datetime.now(SH)
    dates = []
    with atomic(conn):
        for entry in entries:
            row = _prepare_entry(entry, default_available_at)
            _insert_snapshot(conn, row)
            dates.append(row["trade_date"])
        if dates:
            _project_dates(conn, dates)
    return sorted(set(dates))


def publish_snapshot(
    conn,
    dataset,
    trade_date,
    payload,
    *,
    snapshot_id,
    source="hithink",
    available_at=None,
    quality="complete",
):
    """Publish one immutable snapshot; only complete revisions switch current."""
    entry = {
        "dataset": dataset,
        "trade_date": trade_date,
        "payload": payload,
        "snapshot_id": snapshot_id,
        "source": source,
        "available_at": available_at,
        "quality": quality,
    }
    publish_snapshots(conn, [entry])
    return str(snapshot_id)


def current_snapshot(conn, dataset, trade_date):
    ensure_schema(conn)
    row = conn.execute(
        """SELECT c.snapshot_id,s.source,s.available_at,s.quality,s.payload_json,
          (SELECT x.snapshot_id FROM hub_snapshots x
           WHERE x.dataset=c.dataset AND x.trade_date=c.trade_date
           ORDER BY x.rowid DESC LIMIT 1) AS latest_snapshot,
          (SELECT x.quality FROM hub_snapshots x
           WHERE x.dataset=c.dataset AND x.trade_date=c.trade_date
           ORDER BY x.rowid DESC LIMIT 1) AS latest_quality
        FROM hub_current c JOIN hub_snapshots s
          ON s.dataset=c.dataset AND s.trade_date=c.trade_date
         AND s.snapshot_id=c.snapshot_id
        WHERE c.dataset=? AND c.trade_date=?""",
        [dataset, str(trade_date)],
    ).fetchone()
    if row is None:
        return None
    (
        snapshot_id,
        source,
        available_at,
        quality,
        payload_json,
        latest_snapshot,
        latest_quality,
    ) = row
    return {
        "snapshot_id": snapshot_id,
        "source": source,
        "available_at": available_at,
        "quality": quality,
        "payload_json": payload_json,
        "payload": json.loads(payload_json),
        "latest_snapshot_id": latest_snapshot,
        "latest_quality": latest_quality,
        "stale": latest_quality != "complete" and latest_snapshot != snapshot_id,
    }


def list_snapshots(conn, dataset=None, trade_date=None):
    ensure_schema(conn)
    sql = """SELECT dataset,trade_date,snapshot_id,source,available_at,quality
             FROM hub_snapshots WHERE 1=1"""
    args = []
    if dataset is not None:
        sql += " AND dataset=?"
        args.append(dataset)
    if trade_date is not None:
        sql += " AND trade_date=?"
        args.append(str(trade_date))
    sql += " ORDER BY rowid"
    columns = [
        "dataset",
        "trade_date",
        "snapshot_id",
        "source",
        "available_at",
        "quality",
    ]
    return [dict(zip(columns, row)) for row in conn.execute(sql, args).fetchall()]


def _previous_complete(conn, dataset, trade_date, current_snapshot_id):
    return conn.execute(
        """SELECT s.snapshot_id FROM hub_snapshots s
        WHERE s.dataset=? AND s.trade_date=? AND s.quality='complete'
          AND s.snapshot_id<>?
          AND s.rowid < (
            SELECT rowid FROM hub_snapshots
            WHERE dataset=? AND trade_date=? AND snapshot_id=?
          )
        ORDER BY s.rowid DESC LIMIT 1""",
        [
            dataset,
            trade_date,
            current_snapshot_id,
            dataset,
            trade_date,
            current_snapshot_id,
        ],
    ).fetchone()


def rollback_snapshot(conn, dataset, trade_date, snapshot_id=None):
    """Explicitly switch one dataset/date back and restore its projection."""
    ensure_schema(conn)
    trade_date = str(trade_date)
    with atomic(conn):
        current = conn.execute(
            "SELECT snapshot_id FROM hub_current WHERE dataset=? AND trade_date=?",
            [dataset, trade_date],
        ).fetchone()
        if current is None:
            raise ValueError("no current snapshot for dataset/date")
        if snapshot_id is None:
            previous = _previous_complete(conn, dataset, trade_date, current[0])
            if previous is None:
                raise ValueError("no previous complete snapshot to roll back to")
            target = previous[0]
        else:
            target = str(snapshot_id)
            row = conn.execute(
                """SELECT quality FROM hub_snapshots
                WHERE dataset=? AND trade_date=? AND snapshot_id=?""",
                [dataset, trade_date, target],
            ).fetchone()
            if row is None:
                raise ValueError("rollback target snapshot not found")
            if row[0] != "complete":
                raise ValueError("rollback target must be complete")
        conn.execute(
            "UPDATE hub_current SET snapshot_id=? WHERE dataset=? AND trade_date=?",
            [target, dataset, trade_date],
        )
        _project_date(conn, trade_date)
    return target


def rollback_batch(conn, trade_date, snapshot_id=None, datasets=None):
    """Explicitly roll back every dataset of a date/batch and restore projection."""
    ensure_schema(conn)
    trade_date = str(trade_date)
    changed = {}
    with atomic(conn):
        if datasets is None:
            sql = "SELECT dataset,snapshot_id FROM hub_current WHERE trade_date=?"
            args = [trade_date]
            if snapshot_id is not None:
                sql += " AND snapshot_id=?"
                args.append(str(snapshot_id))
            rows = conn.execute(sql, args).fetchall()
        else:
            rows = []
            for dataset in datasets:
                row = conn.execute(
                    "SELECT dataset,snapshot_id FROM hub_current WHERE trade_date=? AND dataset=?",
                    [trade_date, dataset],
                ).fetchone()
                if row is not None:
                    rows.append(row)
        if snapshot_id is not None:
            rows = [row for row in rows if row[1] == str(snapshot_id)]
        if not rows:
            raise ValueError("no matching current snapshot to roll back")
        for dataset, current in rows:
            previous = _previous_complete(conn, dataset, trade_date, current)
            if previous is None:
                raise ValueError(f"no previous complete snapshot for {dataset}")
            target = previous[0]
            conn.execute(
                "UPDATE hub_current SET snapshot_id=? WHERE dataset=? AND trade_date=?",
                [target, dataset, trade_date],
            )
            changed[dataset] = target
        _project_date(conn, trade_date)
    return changed


def restore_batch_snapshot(conn, trade_date, snapshot_id, datasets=None):
    """Explicitly switch datasets of one date to a verified complete revision."""
    ensure_schema(conn)
    trade_date = str(trade_date)
    snapshot_id = str(snapshot_id)
    changed = {}
    with atomic(conn):
        if datasets is None:
            rows = conn.execute(
                """SELECT DISTINCT dataset FROM hub_snapshots
                WHERE trade_date=? AND snapshot_id=? AND quality='complete'""",
                [trade_date, snapshot_id],
            ).fetchall()
            datasets = [row[0] for row in rows]
        if not datasets:
            raise ValueError("target snapshot has no complete datasets for date")
        for dataset in datasets:
            row = conn.execute(
                """SELECT quality FROM hub_snapshots
                WHERE dataset=? AND trade_date=? AND snapshot_id=?""",
                [dataset, trade_date, snapshot_id],
            ).fetchone()
            if row is None:
                raise ValueError(f"target snapshot not found for {dataset}")
            if row[0] != "complete":
                raise ValueError(f"target snapshot is not complete for {dataset}")
            conn.execute(
                "UPDATE hub_current SET snapshot_id=? WHERE dataset=? AND trade_date=?",
                [snapshot_id, dataset, trade_date],
            )
            changed[dataset] = snapshot_id
        _project_date(conn, trade_date)
    return changed


def restore_projection(conn, trade_dates=None):
    """Restore the SQLite projection from current published snapshots."""
    ensure_schema(conn)
    if trade_dates is None:
        dates = [
            str(row[0])
            for row in conn.execute(
                "SELECT DISTINCT trade_date FROM hub_current ORDER BY trade_date"
            ).fetchall()
        ]
    else:
        dates = [str(day) for day in trade_dates]
    with atomic(conn):
        _project_dates(conn, dates)
    return dates


def _dump_value(value):
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    return value


def _iter_snapshot_entries(db, first, snapshot_id, source, available_at):
    """Stream per-day payloads from computed DuckDB tables, one day at a time."""
    days = [
        r[0]
        for r in db.execute(
            """SELECT trade_date FROM (
                 SELECT DISTINCT trade_date FROM sessions WHERE trade_date>=?
                 ORDER BY trade_date DESC) ORDER BY trade_date""",
            [first],
        ).fetchall()
    ]
    try:
        covered_kinds = {
            (r[0], r[1])
            for r in db.execute(
                "SELECT DISTINCT trade_date,kind FROM coverage"
            ).fetchall()
        }
    except Exception:
        covered_kinds = set()
    for day in days:
        trade_date = day.isoformat() if hasattr(day, "isoformat") else str(day)
        bars = []
        missing = set()
        cursor = db.execute(
            """SELECT split_part(thscode,'.',1),open_price,high_price,low_price,
                      close_price,volume::BIGINT,turnover
            FROM bars WHERE trade_date=? ORDER BY thscode""",
            [day],
        )
        while batch := cursor.fetchmany(5000):
            for code, open_price, high, low, close, volume, amount in batch:
                values = [
                    _dump_value(open_price),
                    _dump_value(high),
                    _dump_value(low),
                    _dump_value(close),
                    _dump_value(volume),
                    _dump_value(amount),
                ]
                for name, value in zip(
                    (
                        "open_price",
                        "high_price",
                        "low_price",
                        "close_price",
                        "volume_shares",
                        "amount_yuan",
                    ),
                    values,
                ):
                    if value is None:
                        missing.add(name)
                bars.append([str(code), *values])
        adjustments = []
        cursor = db.execute(
            """SELECT split_part(thscode,'.',1),dividend,new_shares,payment
            FROM actions WHERE trade_date=? ORDER BY thscode""",
            [day],
        )
        while batch := cursor.fetchmany(5000):
            for code, dividend, new_shares, payment in batch:
                adjustments.append(
                    [
                        str(code),
                        _dump_value(dividend),
                        _dump_value(new_shares),
                        _dump_value(payment),
                    ]
                )
        payload = {"bars": bars, "adjustments": adjustments}
        if missing:
            payload["missing_fields"] = sorted(missing)
        yield {
            "dataset": "daily_bars",
            "trade_date": trade_date,
            "snapshot_id": snapshot_id,
            "source": source,
            "available_at": available_at,
            "quality": "partial" if missing else "complete",
            "payload": payload,
        }

        for kind in KINDS:
            dataset = POOL_DATASETS.get(kind)
            if dataset is None:
                continue
            codes = []
            invalid = False
            cursor = db.execute(
                """SELECT detail->>'ticker' FROM pools
                WHERE trade_date=? AND kind=? ORDER BY 1""",
                [day, kind],
            )
            while batch := cursor.fetchmany(5000):
                for (ticker,) in batch:
                    if _is_code(str(ticker)):
                        codes.append(str(ticker))
                    else:
                        invalid = True
            covered = (day, kind) in covered_kinds
            if covered:
                payload = {"codes": codes}
                quality = "complete"
                if invalid:
                    payload["missing_fields"] = ["ticker"]
                    quality = "partial"
            elif codes or invalid:
                payload = {
                    "codes": codes,
                    "missing_fields": ["coverage"] + (["ticker"] if invalid else []),
                    "reason": "uncovered_pool_rows",
                }
                quality = "partial"
            else:
                # Never present an unobserved or incomplete page as a valid empty pool.
                payload = {"missing_fields": ["coverage"], "reason": "missing_pool"}
                quality = "failed"
            yield {
                "dataset": dataset,
                "trade_date": trade_date,
                "snapshot_id": snapshot_id,
                "source": source,
                "available_at": available_at,
                "quality": quality,
                "payload": payload,
            }



def sync(
    db,
    target,
    depth=21,
    *,
    snapshot_id=None,
    source="hithink",
    available_at=None,
    connection=None,
):
    """Publish recent computed days and projection through immutable snapshots."""
    first = db.execute(
        "SELECT min(trade_date) FROM (SELECT trade_date FROM sessions ORDER BY n DESC LIMIT ?)",
        [depth],
    ).fetchone()[0]
    if first is None:
        raise ValueError("No sessions available for sync")
    end = db.execute("SELECT max(trade_date) FROM sessions").fetchone()[0]
    end_text = end.isoformat() if hasattr(end, "isoformat") else str(end)
    snapshot_id = snapshot_id or f"v1@{end_text}"
    available_at = available_at or datetime.now(SH)
    entries = _iter_snapshot_entries(db, first, snapshot_id, source, available_at)
    if connection is not None:
        publish_snapshots(connection, entries)
        return
    with sqlite3.connect(str(target), timeout=15) as dest:
        publish_snapshots(dest, entries)


def export_outputs(db, folder):
    """Export replay/members/signals into the staged batch directory."""
    folder = Path(folder)
    for table, ext in [
        ("replay", "csv"),
        ("members", "parquet"),
        ("signals", "parquet"),
    ]:
        fmt = "CSV, HEADER" if ext == "csv" else "PARQUET, COMPRESSION ZSTD"
        db.execute(
            f"COPY (SELECT * FROM {table} ORDER BY n) TO ? (FORMAT {fmt})",
            [str(folder / f"{table}.{ext}")],
        )


def _file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def verify_manifest(manifest_file):
    """Verify a sealed batch manifest and every listed artifact checksum."""
    manifest_file = Path(manifest_file)
    if not manifest_file.is_file():
        raise RuntimeError(f"Missing batch manifest: {manifest_file}")
    manifest = json.loads(manifest_file.read_text())
    if manifest.get("complete") is not True:
        raise RuntimeError(f"Incomplete batch manifest: {manifest_file}")
    files = manifest.get("files") or {}
    if not files:
        raise RuntimeError(f"Batch manifest lists no files: {manifest_file}")
    folder = manifest_file.parent
    for name, info in files.items():
        path = folder / name
        if not path.is_file():
            raise RuntimeError(f"Missing batch artifact: {path}")
        if path.stat().st_size != info.get("size"):
            raise RuntimeError(f"Changed batch artifact size: {name}")
        if _file_sha256(path) != info.get("sha256"):
            raise RuntimeError(f"Changed batch artifact checksum: {name}")
    return manifest


def _snapshot_exists(conn, snapshot_id):
    try:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT 1 FROM hub_snapshots WHERE snapshot_id=? LIMIT 1", [snapshot_id]
        ).fetchone()
    except sqlite3.Error:
        return False
    return row is not None


def _pointer_payload(end, revision, final, snapshot_id, source="hithink"):
    return {
        "end": str(end),
        "revision": str(revision),
        "build": str(Path(final).resolve()),
        "snapshot_id": str(snapshot_id),
        "source": str(source),
        "published_at": datetime.now(SH).isoformat(),
    }


def _switch_pointer_and_commit(conn, pointer, payload):
    """Write the file pointer inside the SQLite transaction; roll back on error."""
    old_pointer = pointer.read_text() if pointer.exists() else None
    pointer.parent.mkdir(parents=True, exist_ok=True)
    tmp = pointer.with_name(pointer.name + ".part")
    replaced = False
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
        tmp.replace(pointer)
        replaced = True
        conn.commit()
    except BaseException:
        conn.rollback()
        if replaced:
            try:
                if old_pointer is None:
                    pointer.unlink(missing_ok=True)
                else:
                    restore = pointer.with_name(pointer.name + ".restore")
                    restore.write_text(old_pointer)
                    restore.replace(pointer)
            except OSError:
                pass
        else:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def build(
    root,
    end,
    target=None,
    *,
    revision="v1",
    depth=21,
    source="hithink",
    available_at=None,
    raw_root=None,
):
    """Build into an immutable revision directory, then publish atomically."""
    root = Path(root)
    batch = batch_dir(root, end, revision)
    if raw_root is None:
        raw = batch if is_batch_dir(batch) else root
    else:
        raw = Path(raw_root)
    params = {
        "end": str(end),
        "revision": str(revision),
        "depth": int(depth),
        "source": str(source),
        "raw_root": str(raw.resolve()),
    }
    key = hashlib.sha256(
        json.dumps(params, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:12]
    out_base = batch / "builds"
    final = out_base / key
    manifest_file = final / "manifest.json"
    reused = manifest_file.exists()
    if reused:
        manifest = verify_manifest(manifest_file)
    else:
        out_base.mkdir(parents=True, exist_ok=True)
        staging = out_base / f".staging-{key}-{uuid.uuid4().hex[:8]}"
        staging.mkdir(parents=True)
        try:
            db_file = staging / "market.duckdb"
            trade_dates = []
            with duckdb.connect(
                str(db_file), config={"threads": 4, "memory_limit": "2500MB"}
            ) as db:
                db.execute("BEGIN")
                bars(db, raw, end)
                collections(db, raw, staging)
                snapshots(db, raw)
                replay(db)
                db.execute("COMMIT")
                export_outputs(db, staging)
                trade_dates = [
                    (r[0].isoformat() if hasattr(r[0], "isoformat") else str(r[0]))
                    for r in db.execute(
                        """SELECT trade_date FROM (
                             SELECT DISTINCT trade_date FROM sessions
                             ORDER BY trade_date DESC LIMIT ?) ORDER BY trade_date""",
                        [depth],
                    ).fetchall()
                ]
                print(
                    db.execute(
                        """SELECT pool_window,count(*),min(trade_date),max(trade_date),
                        round(avg(active),1),median(active),quantile_disc(active,0.95),max(active)
                        FROM replay GROUP BY ALL"""
                    ).fetchall()
                )
            files = {}
            for name in ("market.duckdb", "replay.csv", "members.parquet", "signals.parquet"):
                path = staging / name
                if not path.is_file():
                    raise RuntimeError(f"Missing batch output: {name}")
                files[name] = {
                    "sha256": _file_sha256(path),
                    "size": path.stat().st_size,
                }
            manifest = {
                "end": str(end),
                "revision": str(revision),
                "depth": int(depth),
                "source": str(source),
                "params": params,
                "complete": True,
                "snapshot_id": f"{revision}@{end}",
                "trade_dates": trade_dates,
                "files": files,
                "created_at": datetime.now(SH).isoformat(),
            }
            (staging / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2)
            )
            staging.rename(final)
        except BaseException:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            raise
    snapshot_id = manifest.get("snapshot_id") or f"{revision}@{end}"
    pointer = root / "batches" / "current.json"
    if reused:
        # A repeat of an older revision is evidence reuse, not a new publication.
        if target is not None:
            with sqlite3.connect(str(target), timeout=15) as conn:
                already = _snapshot_exists(conn, snapshot_id)
        else:
            already = pointer.exists() and manifest.get("snapshot_id") is not None
        if already:
            return manifest
    if target is not None:
        conn = sqlite3.connect(str(target), timeout=15)
        try:
            conn.execute("BEGIN")
            with duckdb.connect(str(final / "market.duckdb"), read_only=True) as db:
                sync(
                    db,
                    target,
                    depth=depth,
                    snapshot_id=snapshot_id,
                    source=source,
                    available_at=available_at,
                    connection=conn,
                )
            _switch_pointer_and_commit(
                conn,
                pointer,
                _pointer_payload(end, revision, final, snapshot_id, source),
            )
        except BaseException:
            conn.close()
            raise
        conn.close()
    else:
        pointer.parent.mkdir(parents=True, exist_ok=True)
        tmp = pointer.with_name(pointer.name + ".part")
        tmp.write_text(
            json.dumps(
                _pointer_payload(end, revision, final, snapshot_id, source),
                ensure_ascii=False,
                indent=2,
            )
        )
        tmp.replace(pointer)
    return manifest


def rollback_build(
    root,
    end,
    revision="v1",
    *,
    build_path=None,
    target=None,
):
    """Roll back both the file pointer and SQLite projection to a verified build."""
    root = Path(root)
    if build_path is not None:
        final = Path(build_path)
        manifest = verify_manifest(final / "manifest.json")
    else:
        out_base = batch_dir(root, end, revision) / "builds"
        candidates = []
        if out_base.is_dir():
            for folder in sorted(out_base.iterdir()):
                if folder.name.startswith(".") or not folder.is_dir():
                    continue
                manifest_file = folder / "manifest.json"
                if not manifest_file.exists():
                    continue
                data = verify_manifest(manifest_file)
                if str(data.get("end")) == str(end) and str(data.get("revision")) == str(revision):
                    candidates.append((folder, data))
        if len(candidates) != 1:
            raise ValueError(
                f"Expected one verified build for {end}/{revision}, found {len(candidates)}"
            )
        final, manifest = candidates[0]
    snapshot_id = manifest.get("snapshot_id") or f"{revision}@{end}"
    dates = list(manifest.get("trade_dates") or [])
    if not dates and target is not None:
        with sqlite3.connect(str(target), timeout=15) as check:
            ensure_schema(check)
            dates = [
                str(row[0])
                for row in check.execute(
                    """SELECT DISTINCT trade_date FROM hub_snapshots
                    WHERE snapshot_id=? AND quality='complete' ORDER BY trade_date""",
                    [snapshot_id],
                ).fetchall()
            ]
    if not dates:
        raise ValueError(f"No published dates recorded for build {final}")
    pointer = root / "batches" / "current.json"
    source = str(manifest.get("source") or "hithink")
    if target is None:
        pointer.parent.mkdir(parents=True, exist_ok=True)
        tmp = pointer.with_name(pointer.name + ".part")
        tmp.write_text(
            json.dumps(
                _pointer_payload(end, revision, final, snapshot_id, source),
                ensure_ascii=False,
                indent=2,
            )
        )
        tmp.replace(pointer)
        return manifest
    conn = sqlite3.connect(str(target), timeout=15)
    try:
        conn.execute("BEGIN")
        for trade_date in dates:
            restore_batch_snapshot(conn, trade_date, snapshot_id)
        _switch_pointer_and_commit(
            conn,
            pointer,
            _pointer_payload(end, revision, final, snapshot_id, source),
        )
    except BaseException:
        conn.close()
        raise
    conn.close()
    return manifest


def resolve_current(root):
    """Resolve the verified current build, falling back only when no pointer exists."""
    root = Path(root)
    pointer = root / "batches" / "current.json"
    if not pointer.exists():
        return {
            "published": False,
            "root": root,
            "output_dir": root,
            "duckdb": root / "market.duckdb",
            "replay_csv": root / "replay.csv",
            "members_parquet": root / "members.parquet",
            "signals_parquet": root / "signals.parquet",
            "raw_root": root,
            "manifest": None,
        }
    try:
        data = json.loads(pointer.read_text())
    except Exception as exc:
        raise RuntimeError(f"Invalid current pointer {pointer}: {exc}") from None
    for key in ("end", "revision", "build", "snapshot_id"):
        if not data.get(key):
            raise RuntimeError(f"Invalid current pointer {pointer}: missing {key}")
    build_dir = Path(data["build"])
    if not build_dir.is_absolute() and not build_dir.exists():
        build_dir = root / build_dir
    manifest = verify_manifest(build_dir / "manifest.json")
    if (
        str(manifest.get("end")) != str(data["end"])
        or str(manifest.get("revision")) != str(data["revision"])
    ):
        raise RuntimeError(f"Pointer/manifest mismatch for {pointer}")
    manifest_snapshot = manifest.get("snapshot_id")
    if manifest_snapshot and str(manifest_snapshot) != str(data["snapshot_id"]):
        raise RuntimeError(f"Pointer snapshot mismatch for {pointer}")
    raw_root_text = (manifest.get("params") or {}).get("raw_root")
    raw_root = Path(raw_root_text) if raw_root_text else root
    return {
        "published": True,
        "root": root,
        "output_dir": build_dir,
        "duckdb": build_dir / "market.duckdb",
        "replay_csv": build_dir / "replay.csv",
        "members_parquet": build_dir / "members.parquet",
        "signals_parquet": build_dir / "signals.parquet",
        "raw_root": raw_root,
        "manifest": manifest,
        "pointer": data,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument(
        "--sync-db",
        type=Path,
        help="Explicitly write the recent monitoring window to SQLite",
    )
    parser.add_argument("--revision", default="v1")
    parser.add_argument("--source", default="hithink")
    parser.add_argument("--depth", type=int, default=21)
    parser.add_argument("--raw-root", type=Path)
    parser.add_argument(
        "--rollback",
        action="store_true",
        help="Explicitly roll back the file pointer and --sync-db to --revision",
    )
    parser.add_argument(
        "--build-path",
        type=Path,
        help="Specific verified build directory for --rollback",
    )
    args = parser.parse_args(argv)
    if args.rollback:
        return rollback_build(
            ROOT,
            args.end.isoformat(),
            args.revision,
            build_path=args.build_path,
            target=args.sync_db,
        )
    return build(
        ROOT,
        args.end.isoformat(),
        args.sync_db,
        revision=args.revision,
        source=args.source,
        depth=args.depth,
        raw_root=args.raw_root,
    )


if __name__ == "__main__":
    main()
