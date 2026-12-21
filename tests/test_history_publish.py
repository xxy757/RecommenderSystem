"""P2 historical batch isolation, immutable publication and rollback tests."""
import io
import json
import sqlite3
import sys
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import re
import runpy

import pytest

import focus_archive
import history_build
import history_source
from history_source import Source, batch_dir, midnight, pool_file, request_file, saved_file


def make_history(root, days, base_price=10.0):
    """Create a minimal legacy-layout raw history directory."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    db = duckdb.connect()
    db.execute(
        """create table daily(date_ms bigint,thscode varchar, open_price double,
        high_price double,low_price double,close_price double, volume int,
        turnover double, adjusted varchar,interval varchar)"""
    )
    for i, day in enumerate(days):
        for code in ["000001.SZ", "000002.SZ"]:
            price = base_price + i
            db.execute(
                "insert into daily values(?,?,?,?,?,?,?,?,?,?)",
                [midnight(day), code, price, price, price, price, 100 + i, 1000.0 + i, "none", "1d"],
            )
    db.execute("copy daily to ? (format parquet)", [str(root / "daily-k.parquet")])
    db.execute(
        """create table acts(thscode varchar,ex_date_ms bigint,
        dividend_per_share double, per_share_bonus double,allotment_ratio double,
        allotment_price double)"""
    )
    db.execute(
        "insert into acts values('000001.SZ',?,1,0,0,0)", [midnight(days[1])]
    )
    db.execute(
        "copy acts to ? (format parquet)",
        [str(root / "adjustment-factors.parquet")],
    )
    db.close()
    (root / "tickers.json").write_text(
        json.dumps(
            {"item": [{"thscode": "000001.SZ", "ticker": "000001", "name": "A"}]}
        )
    )
    (root / "industry.json").write_text(json.dumps({"item": []}))
    (root / "cn_concept.json").write_text(json.dumps({"item": []}))
    (root / f"limit-up{days[-2]}.json").write_text(
        json.dumps(
            {
                "pagination": {"page": 1, "pages": 1, "total": 1},
                "item": [{"ticker": "000001", "thscode": "000001.SZ"}],
            }
        )
    )
    (root / f"limit-up{days[-1]}.json").write_text(
        json.dumps(
            {
                "pagination": {"page": 1, "pages": 1, "total": 0},
                "item": [],
            }
        )
    )
    (root / f"limit-break{days[-1]}.json").write_text(
        json.dumps(
            {
                "pagination": {"page": 1, "pages": 1, "total": 1},
                "item": [{"ticker": "000002", "thscode": "000002.SZ"}],
            }
        )
    )
    return root


def test_source_batch_isolation_and_resume(tmp_path, monkeypatch):
    root = tmp_path / "history"
    root.mkdir()
    original = root / "limit-up2026-12-01.json"
    original.write_text(json.dumps({"original": True}))

    calls = []

    def fake_read(self, path, **params):
        calls.append((path, params))
        return {"value": len(calls), "params": params}

    monkeypatch.setattr(Source, "read", fake_read)
    src = Source(root, "key", batch_end="2026-12-01", revision="v1")
    first = src.save(
        "limit-up2026-12-01",
        "a-share/special-data/limit-up-pool",
        date_ms=midnight("2026-12-01"),
        size=200,
        page=1,
    )
    again = src.save(
        "limit-up2026-12-01",
        "a-share/special-data/limit-up-pool",
        date_ms=midnight("2026-12-01"),
        size=200,
        page=1,
    )
    assert again == first
    assert len(calls) == 1
    assert original.read_text() == json.dumps({"original": True})

    other_params = src.save(
        "limit-up2026-12-01",
        "a-share/special-data/limit-up-pool",
        date_ms=midnight("2026-12-01"),
        size=100,
        page=1,
    )
    assert other_params != first and len(calls) == 2

    v2 = Source(root, "key", batch_end="2026-12-01", revision="v2")
    assert v2.save(
        "limit-up2026-12-01",
        "a-share/special-data/limit-up-pool",
        date_ms=midnight("2026-12-01"),
        size=200,
        page=1,
    ) != first
    other_day = Source(root, "key", batch_end="2026-12-02", revision="v1")
    assert other_day.save(
        "limit-up2026-12-02",
        "a-share/special-data/limit-up-pool",
        date_ms=midnight("2026-12-02"),
        size=200,
        page=1,
    ) != first

    batch = batch_dir(root, "2026-12-01", "v1")
    assert pool_file(batch, "limit-up", "2026-12-01").is_file()
    assert not (root / "batches" / "2026-12-01" / "v1" / "limit-up2026-12-01.json").exists()

    # A fresh process/resume of the same batch reuses files without network reads.
    monkeypatch.setattr(
        Source, "read", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
    )
    resumed = Source(root, "key", batch_end="2026-12-01", revision="v1")
    assert resumed.save(
        "limit-up2026-12-01",
        "a-share/special-data/limit-up-pool",
        date_ms=midnight("2026-12-01"),
        size=200,
        page=1,
    ) == first


def test_snapshot_publication_payload_and_pool_clear():
    conn = sqlite3.connect(":memory:")
    history_build.ensure_schema(conn)
    daily = {
        "bars": [
            ["000001", 10.0, 11.0, 9.5, 10.5, 500, 5150.0],
            ["000002", 5.0, 5.2, 4.9, 5.1, 300, 1530.0],
        ],
        "adjustments": [["000001", 1.0, 0.0, 0.0]],
    }
    history_build.publish_snapshot(
        conn,
        "daily_bars",
        "2026-12-10",
        daily,
        snapshot_id="r1",
        source="hithink",
        available_at="2026-12-10T16:00:00+08:00",
    )
    history_build.publish_snapshot(
        conn, "limit_up", "2026-12-10", {"codes": ["000001"]}, snapshot_id="r1"
    )
    history_build.publish_snapshot(
        conn, "broken", "2026-12-10", {"codes": ["000002"]}, snapshot_id="r1"
    )
    conn.execute(
        "INSERT INTO hub_focus_signals VALUES('2026-12-10','000009','touch')"
    )
    assert conn.execute("select count(*) from hub_daily_bars").fetchone() == (2,)
    assert conn.execute("select count(*) from hub_adjustments").fetchone() == (1,)
    assert conn.execute(
        "select stock_code,reason from hub_focus_signals order by stock_code"
    ).fetchall() == [
        ("000001", "limit_up"),
        ("000002", "broken"),
        ("000009", "touch"),
    ]
    payload = history_build.current_snapshot(conn, "daily_bars", "2026-12-10")
    assert payload["source"] == "hithink"
    assert payload["available_at"].endswith("+08:00")
    assert payload["payload"] == daily
    assert json.loads(payload["payload_json"]) == daily

    # A complete empty pool clears only that pool.
    history_build.publish_snapshot(
        conn, "limit_up", "2026-12-10", {"codes": []}, snapshot_id="r2"
    )
    assert conn.execute(
        "select stock_code,reason from hub_focus_signals order by stock_code"
    ).fetchall() == [("000002", "broken"), ("000009", "touch")]
    assert history_build.current_snapshot(conn, "limit_up", "2026-12-10")[
        "snapshot_id"
    ] == "r2"
    assert history_build.current_snapshot(conn, "broken", "2026-12-10")[
        "snapshot_id"
    ] == "r1"

    # Other dates do not read or overwrite this date.
    history_build.publish_snapshot(
        conn,
        "daily_bars",
        "2026-12-11",
        {"bars": [["000001", 20.0, 21.0, 19.0, 20.5, 600, 12300.0]]},
        snapshot_id="r1",
    )
    assert conn.execute(
        "select trade_date,count(*) from hub_daily_bars group by trade_date order by trade_date"
    ).fetchall() == [("2026-12-10", 2), ("2026-12-11", 1)]

    # Schema columns required by the shared publication contract are non-null.
    for table in ("hub_snapshots", "hub_current"):
        info = conn.execute(f"PRAGMA table_info({table})").fetchall()
        assert all(column[3] == 1 for column in info)


def test_snapshot_failed_partial_rollback_and_immutability():
    conn = sqlite3.connect(":memory:")
    day = "2026-12-10"
    payload_old = {"bars": [["000001", 10, 10, 10, 10, 100, 1000]]}
    payload_new = {"bars": [["000001", 20, 20, 20, 20, 200, 4000]]}
    history_build.publish_snapshot(
        conn,
        "daily_bars",
        day,
        payload_old,
        snapshot_id="r1",
        available_at="2026-12-10T16:00:00+08:00",
    )
    # Same revision/content later is idempotent and keeps the first visible time.
    history_build.publish_snapshot(
        conn,
        "daily_bars",
        day,
        payload_old,
        snapshot_id="r1",
        available_at="2026-12-10T17:00:00+08:00",
    )
    assert history_build.current_snapshot(conn, "daily_bars", day)[
        "available_at"
    ] == "2026-12-10T16:00:00+08:00"
    assert conn.execute("select count(*) from hub_snapshots").fetchone() == (1,)

    with pytest.raises(ValueError):
        history_build.publish_snapshot(
            conn, "daily_bars", day, payload_new, snapshot_id="r1"
        )
    assert conn.execute(
        "select close_price from hub_daily_bars where stock_code='000001'"
    ).fetchone() == (10,)

    history_build.publish_snapshot(
        conn,
        "daily_bars",
        day,
        {"bars": [], "missing_fields": ["amount_yuan"]},
        snapshot_id="r2",
        quality="partial",
    )
    current = history_build.current_snapshot(conn, "daily_bars", day)
    assert current["snapshot_id"] == "r1"
    assert current["stale"] is True
    assert current["latest_quality"] == "partial"
    assert conn.execute(
        "select close_price from hub_daily_bars where stock_code='000001'"
    ).fetchone() == (10,)

    history_build.publish_snapshot(
        conn,
        "daily_bars",
        day,
        {"bars": [], "error": "timeout"},
        snapshot_id="r3",
        quality="failed",
    )
    assert history_build.current_snapshot(conn, "daily_bars", day)[
        "snapshot_id"
    ] == "r1"

    history_build.publish_snapshot(
        conn, "daily_bars", day, payload_new, snapshot_id="r4"
    )
    assert history_build.current_snapshot(conn, "daily_bars", day)[
        "snapshot_id"
    ] == "r4"
    assert history_build.current_snapshot(conn, "daily_bars", day)["stale"] is False
    assert conn.execute(
        "select close_price from hub_daily_bars where stock_code='000001'"
    ).fetchone() == (20,)

    # Explicit rollback skips partial/failed revisions and restores projection.
    assert history_build.rollback_snapshot(conn, "daily_bars", day) == "r1"
    assert conn.execute(
        "select close_price from hub_daily_bars where stock_code='000001'"
    ).fetchone() == (10,)
    assert history_build.rollback_snapshot(
        conn, "daily_bars", day, snapshot_id="r4"
    ) == "r4"
    assert conn.execute(
        "select close_price from hub_daily_bars where stock_code='000001'"
    ).fetchone() == (20,)
    with pytest.raises(ValueError):
        history_build.rollback_snapshot(conn, "daily_bars", day, snapshot_id="r2")


def test_focus_import_publishes_snapshots_and_failure_keeps_old(tmp_path, monkeypatch):
    engine = duckdb.connect()
    file = tmp_path / "daily.parquet"
    engine.execute(
        """COPY (SELECT '000001.SZ' thscode,'none' adjusted,'1d' AS "interval",
        epoch_ms(timestamp '2026-12-05 16:00:00' + i * interval 1 day) date_ms,
        10 open_price,11 high_price,9 low_price,10.5 close_price,500 volume,5150 turnover
        FROM range(-5,1) t(i)) TO ? (FORMAT PARQUET)""",
        [str(file)],
    )
    db = sqlite3.connect(":memory:")
    end = date(2026, 12, 6)
    days = focus_archive.import_history(
        db,
        engine,
        file,
        end,
        revision="r1",
        source="hithink",
        available_at="2026-12-06T16:00:00+08:00",
    )
    assert str(days[0]) == "2026-12-06"
    snap = history_build.current_snapshot(db, "daily_bars", "2026-12-06")
    assert snap["snapshot_id"] == "r1@2026-12-06"
    assert snap["source"] == "hithink"
    assert snap["available_at"] == "2026-12-06T16:00:00+08:00"
    assert snap["payload"]["bars"][0][0] == "000001"
    assert db.execute("select count(*) from hub_daily_bars").fetchone() == (6,)

    monkeypatch.setattr(
        focus_archive,
        "api",
        lambda path, **kw: {
            "item": [{"ticker": "000001" if "break" in path else "000002"}],
            "pagination": {"pages": 1},
        },
    )
    monkeypatch.setattr(focus_archive.time, "sleep", lambda _: None)
    focus_archive.import_pools(
        db,
        days[:2],
        revision="r1",
        available_at="2026-12-06T16:00:00+08:00",
    )
    old_signals = db.execute(
        "select trade_date,stock_code,reason from hub_focus_signals order by 1,2"
    ).fetchall()
    old_current = db.execute(
        "select dataset,trade_date,snapshot_id from hub_current order by 1,2"
    ).fetchall()
    assert len(old_signals) == 4

    # One pool failure must not switch any new complete revision.
    monkeypatch.setattr(
        focus_archive,
        "api",
        lambda path, **kw: (_ for _ in ()).throw(RuntimeError("timeout")),
    )
    with pytest.raises(RuntimeError):
        focus_archive.import_pools(
            db, days[:2], revision="r2", available_at="2026-12-07T16:00:00+08:00"
        )
    assert db.execute(
        "select trade_date,stock_code,reason from hub_focus_signals order by 1,2"
    ).fetchall() == old_signals
    assert db.execute(
        "select dataset,trade_date,snapshot_id from hub_current order by 1,2"
    ).fetchall() == old_current
    failed = db.execute(
        "select count(*) from hub_snapshots where quality='failed'"
    ).fetchone()[0]
    assert failed == 4
    current = history_build.current_snapshot(db, "limit_up", str(days[0]))
    assert current["snapshot_id"] == "r1@2026-12-06"
    assert current["stale"] is True


def test_focus_bootstrap_uses_unified_publication(tmp_path, monkeypatch):
    db_path = tmp_path / "hub.db"
    sqlite3.connect(db_path).close()
    engine = duckdb.connect()
    parquet_file = tmp_path / "input.parquet"
    engine.execute(
        """COPY (SELECT '000001.SZ' thscode,'none' adjusted,'1d' AS "interval",
        epoch_ms(timestamp '2026-12-09 16:00:00' + i * interval 1 day) date_ms,
        10 open_price,11 high_price,9 low_price,10.5 close_price,500 volume,5150 turnover
        FROM range(-2,1) t(i)) TO ? (FORMAT PARQUET)""",
        [str(parquet_file)],
    )
    raw_bytes = parquet_file.read_bytes()

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

    @contextmanager
    def fake_urlopen(url, timeout=0):
        yield Response(raw_bytes)

    def fake_api(path, **kw):
        if path.startswith("dump/"):
            return {"presigned_url": "https://example.test/daily-k.parquet"}
        return {
            "item": [{"ticker": "000001" if "break" in path else "000002"}],
            "pagination": {"pages": 1},
        }

    monkeypatch.setattr(focus_archive, "api", fake_api)
    monkeypatch.setattr(focus_archive, "urlopen", fake_urlopen)
    monkeypatch.setattr(focus_archive.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "focus_archive.py",
            "--date",
            "2026-12-10",
            "--db",
            str(db_path),
            "--bootstrap",
            "--revision",
            "boot",
        ],
    )
    focus_archive.main()
    with sqlite3.connect(db_path) as conn:
        datasets = {
            row[0]
            for row in conn.execute(
                "select distinct dataset from hub_snapshots where quality='complete'"
            ).fetchall()
        }
        assert {"daily_bars", "limit_up", "broken"} <= datasets
        current = {
            row[0]
            for row in conn.execute("select distinct snapshot_id from hub_current")
        }
        assert current == {"boot@2026-12-10"}
        assert conn.execute("select count(*) from hub_daily_bars").fetchone()[0] > 0
        assert conn.execute(
            "select count(*) from hub_focus_signals where reason='broken'"
        ).fetchone()[0] > 0


def test_build_batch_isolation_failures_rollback_and_pointer(tmp_path, monkeypatch):
    days = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(5)]
    root = make_history(tmp_path / "history", days, base_price=10.0)
    end = days[-1]
    target = tmp_path / "hub.db"
    original_daily = (root / "daily-k.parquet").read_bytes()

    manifest_v1 = history_build.build(
        root,
        end,
        target,
        revision="v1",
        available_at="2026-01-05T16:00:00+08:00",
    )
    assert manifest_v1["complete"] is True
    assert (root / "market.duckdb").exists() is False
    assert (root / "daily-k.parquet").read_bytes() == original_daily
    pointer_v1 = json.loads((root / "batches" / "current.json").read_text())
    assert pointer_v1["revision"] == "v1"
    with sqlite3.connect(target) as conn:
        assert history_build.current_snapshot(conn, "daily_bars", end)[
            "snapshot_id"
        ] == f"v1@{end}"
        assert conn.execute(
            "select close_price from hub_daily_bars where trade_date=? and stock_code='000001'",
            [end],
        ).fetchone() == (14.0,)
        current_v1 = conn.execute(
            "select dataset,trade_date,snapshot_id from hub_current order by 1,2"
        ).fetchall()

    # Same revision repeated after seconds must not conflict or change evidence.
    manifest_again = history_build.build(
        root,
        end,
        target,
        revision="v1",
        available_at="2026-01-05T16:05:00+08:00",
    )
    assert manifest_again["files"] == manifest_v1["files"]
    assert json.loads((root / "batches" / "current.json").read_text())["build"] == pointer_v1["build"]
    with sqlite3.connect(target) as conn:
        assert conn.execute(
            "select dataset,trade_date,snapshot_id from hub_current order by 1,2"
        ).fetchall() == current_v1

    # Change source data and publish a new revision.
    make_history(root, days, base_price=20.0)
    manifest_v2 = history_build.build(
        root, end, target, revision="v2", available_at="2026-01-05T17:00:00+08:00"
    )
    pointer_v2 = json.loads((root / "batches" / "current.json").read_text())
    assert pointer_v2["revision"] == "v2"
    with sqlite3.connect(target) as conn:
        assert history_build.current_snapshot(conn, "daily_bars", end)[
            "snapshot_id"
        ] == f"v2@{end}"
        assert conn.execute(
            "select close_price from hub_daily_bars where trade_date=? and stock_code='000001'",
            [end],
        ).fetchone() == (24.0,)
        current_v2 = conn.execute(
            "select dataset,trade_date,snapshot_id from hub_current order by 1,2"
        ).fetchall()

    # Re-running the older published revision must not switch back.
    history_build.build(
        root, end, target, revision="v1", available_at="2026-01-05T18:00:00+08:00"
    )
    assert json.loads((root / "batches" / "current.json").read_text())["build"] == pointer_v2["build"]
    with sqlite3.connect(target) as conn:
        assert conn.execute(
            "select dataset,trade_date,snapshot_id from hub_current order by 1,2"
        ).fetchall() == current_v2
        assert conn.execute(
            "select close_price from hub_daily_bars where trade_date=? and stock_code='000001'",
            [end],
        ).fetchone() == (24.0,)

    # DuckDB failure leaves old pointer/current/projection untouched.
    original_replay = history_build.replay
    monkeypatch.setattr(
        history_build, "replay", lambda db: (_ for _ in ()).throw(RuntimeError("duckdb"))
    )
    with pytest.raises(RuntimeError):
        history_build.build(root, end, target, revision="v3")
    monkeypatch.setattr(history_build, "replay", original_replay)

    # Parquet export failure also leaves old state untouched.
    original_export = history_build.export_outputs
    monkeypatch.setattr(
        history_build,
        "export_outputs",
        lambda db, folder: (_ for _ in ()).throw(OSError("parquet")),
    )
    with pytest.raises(OSError):
        history_build.build(root, end, target, revision="v3")
    monkeypatch.setattr(history_build, "export_outputs", original_export)

    # SQLite publication failure leaves old state untouched, and leaves the
    # sealed files available for an idempotent retry.
    original_publish = history_build.publish_snapshots
    monkeypatch.setattr(
        history_build,
        "publish_snapshots",
        lambda conn, entries: (_ for _ in ()).throw(sqlite3.OperationalError("sqlite")),
    )
    with pytest.raises(sqlite3.OperationalError):
        history_build.build(root, end, target, revision="v3")
    monkeypatch.setattr(history_build, "publish_snapshots", original_publish)
    assert json.loads((root / "batches" / "current.json").read_text())["build"] == pointer_v2["build"]
    with sqlite3.connect(target) as conn:
        assert conn.execute(
            "select dataset,trade_date,snapshot_id from hub_current order by 1,2"
        ).fetchall() == current_v2

    # SQLite success followed by pointer write failure must roll SQLite back.
    original_replace = Path.replace

    def fail_pointer_replace(self, destination):
        if str(destination).endswith("current.json"):
            raise OSError("pointer write failed")
        return original_replace(self, destination)

    monkeypatch.setattr(Path, "replace", fail_pointer_replace)
    with pytest.raises(OSError):
        history_build.build(root, end, target, revision="v3")
    monkeypatch.setattr(Path, "replace", original_replace)
    assert json.loads((root / "batches" / "current.json").read_text())["build"] == pointer_v2["build"]
    with sqlite3.connect(target) as conn:
        assert conn.execute(
            "select dataset,trade_date,snapshot_id from hub_current order by 1,2"
        ).fetchall() == current_v2
        assert conn.execute(
            "select count(*) from hub_snapshots where snapshot_id=?",
            [f"v3@{end}"],
        ).fetchone() == (0,)

    manifest_v3 = history_build.build(
        root, end, target, revision="v3", available_at="2026-01-05T19:00:00+08:00"
    )
    pointer_v3 = json.loads((root / "batches" / "current.json").read_text())
    assert pointer_v3["revision"] == "v3"
    assert manifest_v3["complete"] is True

    # File + SQLite rollback to the old verified revision restores projection.
    history_build.rollback_build(root, end, "v1", target=target)
    pointer_rolled = json.loads((root / "batches" / "current.json").read_text())
    assert pointer_rolled["build"] == pointer_v1["build"]
    with sqlite3.connect(target) as conn:
        assert history_build.current_snapshot(conn, "daily_bars", end)[
            "snapshot_id"
        ] == f"v1@{end}"
        assert conn.execute(
            "select close_price from hub_daily_bars where trade_date=? and stock_code='000001'",
            [end],
        ).fetchone() == (14.0,)
        # Later revisions remain as evidence.
        assert conn.execute(
            "select count(distinct snapshot_id) from hub_snapshots where dataset='daily_bars'"
        ).fetchone()[0] >= 3

    # Reusing a manifest verifies every artifact exists and matches its checksum.
    v2_dir = Path(pointer_v2["build"])
    (v2_dir / "replay.csv").write_text("corrupted")
    with pytest.raises(RuntimeError):
        history_build.build(root, end, target, revision="v2")
    with sqlite3.connect(target) as conn:
        assert history_build.current_snapshot(conn, "daily_bars", end)[
            "snapshot_id"
        ] == f"v1@{end}"


def test_build_reads_isolated_source_batch_paths(tmp_path):
    days = [(date(2026, 2, 1) + timedelta(days=i)).isoformat() for i in range(3)]
    root = tmp_path / "history"
    raw = make_history(tmp_path / "legacy", days, base_price=30.0)
    batch = batch_dir(root, days[-1], "rv")
    (batch / "requests").mkdir(parents=True, exist_ok=True)
    # Place raw files at the request-isolated paths used by history_source.
    for name in ("daily-k", "adjustment-factors"):
        target = history_source.dump_file(batch, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((raw / f"{name}.parquet").read_bytes())
    tickers = saved_file(
        batch, "tickers", "meta/tickers/list", "json", asset_type="a-share", limit=10000
    )
    tickers.parent.mkdir(parents=True, exist_ok=True)
    tickers.write_text((raw / "tickers.json").read_text())
    for kind in ("industry", "cn_concept"):
        target = saved_file(
            batch, kind, "a-share-index/catalog/ths-index-list", "json", tag=kind
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((raw / f"{kind}.json").read_text())
    for kind in history_source.KINDS[:2]:
        for day in (days[-2], days[-1]):
            source = raw / f"{kind}{day}.json"
            if source.exists():
                target = pool_file(batch, kind, day)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(source.read_text())

    target_db = tmp_path / "hub.db"
    manifest = history_build.build(root, days[-1], target_db, revision="rv")
    assert manifest["complete"] is True
    with sqlite3.connect(target_db) as conn:
        assert history_build.current_snapshot(conn, "daily_bars", days[-1])[
            "payload"
        ]["bars"][0][4] == 32.0


def test_build_missing_pool_records_failure_and_keeps_old_current(tmp_path):
    days = [(date(2026, 3, 1) + timedelta(days=i)).isoformat() for i in range(3)]
    root = make_history(tmp_path / "history", days, base_price=10.0)
    target = tmp_path / "hub.db"
    history_build.build(root, days[-1], target, revision="v1")
    with sqlite3.connect(target) as conn:
        old = history_build.current_snapshot(conn, "limit_up", days[-2])
        assert old["snapshot_id"] == f"v1@{days[-1]}"
        assert old["payload"]["codes"] == ["000001"]
        # limit_down was never observed and must not be stored as a complete empty pool.
        missing = conn.execute(
            """select quality,payload_json from hub_snapshots
            where dataset='limit_down' and trade_date=? and quality='failed'""",
            [days[-1]],
        ).fetchone()
        assert missing is not None
        payload = json.loads(missing[1])
        assert "codes" not in payload
        assert payload["reason"] == "missing_pool"
        assert "coverage" in payload["missing_fields"]

    # Removing the limit-up page must not clear the previous complete pool.
    (root / f"limit-up{days[-2]}.json").unlink()
    history_build.build(root, days[-1], target, revision="v2")
    with sqlite3.connect(target) as conn:
        current = history_build.current_snapshot(conn, "limit_up", days[-2])
        assert current["snapshot_id"] == f"v1@{days[-1]}"
        assert current["stale"] is True
        assert current["latest_quality"] == "failed"
        assert current["payload"]["codes"] == ["000001"]
        assert conn.execute(
            "select stock_code from hub_focus_signals where trade_date=? and reason='limit_up'",
            [days[-2]],
        ).fetchall() == [("000001",)]


def test_resolve_current_and_rollback_does_not_switch_on_rerun(tmp_path, monkeypatch):
    days = [(date(2026, 4, 1) + timedelta(days=i)).isoformat() for i in range(3)]
    root = make_history(tmp_path / "history", days, base_price=10.0)
    end = days[-1]
    target = tmp_path / "hub.db"
    legacy = history_build.resolve_current(root)
    assert legacy["published"] is False
    assert legacy["duckdb"] == root / "market.duckdb"

    manifest_v1 = history_build.build(root, end, target, revision="v1")
    resolved = history_build.resolve_current(root)
    assert resolved["published"] is True
    assert resolved["duckdb"].is_file()
    assert str(resolved["output_dir"]).startswith(str(root / "batches"))
    assert resolved["raw_root"] == root
    assert resolved["manifest"]["revision"] == "v1"

    history_build.build(root, end, target, revision="v2")
    pointer_v2 = json.loads((root / "batches" / "current.json").read_text())
    history_build.rollback_build(root, end, "v1", target=target)
    pointer_v1 = json.loads((root / "batches" / "current.json").read_text())
    assert pointer_v1["revision"] == "v1"
    with sqlite3.connect(target) as conn:
        assert history_build.current_snapshot(conn, "daily_bars", end)[
            "snapshot_id"
        ] == f"v1@{end}"

    # Re-running the rolled-back-away v2 must not switch pointer or SQLite.
    history_build.build(root, end, target, revision="v2")
    assert json.loads((root / "batches" / "current.json").read_text()) == pointer_v1
    with sqlite3.connect(target) as conn:
        assert history_build.current_snapshot(conn, "daily_bars", end)[
            "snapshot_id"
        ] == f"v1@{end}"

    # A broken pointer is an error, never a silent fallback to the old directory.
    pointer = root / "batches" / "current.json"
    good_pointer = pointer.read_text()
    pointer.write_text("{broken")
    with pytest.raises(RuntimeError):
        history_build.resolve_current(root)
    pointer.write_text(json.dumps({**json.loads(good_pointer), "build": str(root / "missing")}))
    with pytest.raises(RuntimeError):
        history_build.resolve_current(root)
    pointer.write_text(good_pointer)
    # Corrupting a published artifact also fails verification.
    (Path(pointer_v1["build"]) / "replay.csv").write_text("corrupted")
    with pytest.raises(RuntimeError):
        history_build.resolve_current(root)


def test_history_build_cli_rollback_updates_pointer_and_sqlite(tmp_path, monkeypatch):
    days = [(date(2026, 5, 1) + timedelta(days=i)).isoformat() for i in range(3)]
    root = make_history(tmp_path / "history", days, base_price=10.0)
    end = days[-1]
    target = tmp_path / "hub.db"
    monkeypatch.setattr(history_build, "ROOT", root)
    history_build.main(
        ["--end", end, "--sync-db", str(target), "--revision", "v1"]
    )
    history_build.main(
        ["--end", end, "--sync-db", str(target), "--revision", "v2"]
    )
    with sqlite3.connect(target) as conn:
        assert history_build.current_snapshot(conn, "daily_bars", end)[
            "snapshot_id"
        ] == f"v2@{end}"
    history_build.main(
        ["--end", end, "--sync-db", str(target), "--revision", "v1", "--rollback"]
    )
    pointer = json.loads((root / "batches" / "current.json").read_text())
    assert pointer["revision"] == "v1"
    with sqlite3.connect(target) as conn:
        assert history_build.current_snapshot(conn, "daily_bars", end)[
            "snapshot_id"
        ] == f"v1@{end}"
        assert conn.execute(
            "select close_price from hub_daily_bars where trade_date=? and stock_code='000001'",
            [end],
        ).fetchone() == (12.0,)


def test_history_view_generates_from_published_directory(tmp_path, monkeypatch):
    days = [(date(2026, 6, 1) + timedelta(days=i)).isoformat() for i in range(3)]
    root = make_history(tmp_path / "history", days, base_price=10.0)
    end = days[-1]
    target = tmp_path / "hub.db"
    history_build.build(root, end, target, revision="v1")
    monkeypatch.setattr(history_source, "ROOT", root)
    view_path = Path(__file__).resolve().parents[1] / "history_view.py"
    runpy.run_path(str(view_path), run_name="__main__")
    resolved = history_build.resolve_current(root)
    output_dir = Path(resolved["output_dir"])
    html_file = output_dir / "index.html"
    assert html_file.is_file()
    html = html_file.read_text()
    links = dict(re.findall(r'<a href="([^"]+)">([^<]+)</a>', html))
    assert links
    hrefs = set(links)
    assert any(href.endswith("replay.csv") for href in hrefs)
    assert any(href.endswith("history_view.py") for href in hrefs)
    for href in hrefs:
        assert (output_dir / href).resolve().is_file(), href
