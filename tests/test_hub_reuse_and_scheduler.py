"""XUE-15 tests: universe cache (H1), hub reuse (H2), single scheduler (H3)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.orm import Base, DailyLimitUp, DailySentiment
from app.repository.hub_source import (
    LIMIT_UP_COLUMNS,
    HubDataUnavailableError,
    load_hub_day_data,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


HUB_SCHEMA = """
CREATE TABLE IF NOT EXISTS hub_limit_pools (
    trade_date TEXT NOT NULL,
    pool_type TEXT NOT NULL,
    stock_code TEXT NOT NULL,
    market TEXT,
    stock_name TEXT,
    price REAL,
    pct_change REAL,
    limit_price REAL,
    amount_yuan REAL,
    float_market_cap REAL,
    turnover_rate REAL,
    board_height INTEGER,
    first_board_time TEXT,
    last_board_time TEXT,
    seal_amount_yuan REAL,
    open_count INTEGER,
    industry TEXT,
    stat_days INTEGER,
    stat_boards INTEGER,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (trade_date, pool_type, stock_code)
);
CREATE TABLE IF NOT EXISTS hub_sentiment_daily (
    trade_date TEXT PRIMARY KEY,
    up_count INTEGER,
    down_count INTEGER,
    flat_count INTEGER,
    limit_up_count INTEGER,
    limit_down_count INTEGER,
    broken_count INTEGER,
    blink_rate REAL,
    max_board_height INTEGER,
    prev_zt_avg_pct REAL,
    total_amount_yi REAL,
    sentiment_score REAL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hub_snapshots (
    dataset TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    source TEXT NOT NULL,
    available_at TEXT NOT NULL,
    quality TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (dataset, trade_date, snapshot_id)
);
CREATE TABLE IF NOT EXISTS hub_current (
    dataset TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    PRIMARY KEY (dataset, trade_date)
);
"""


def _init_hub_db(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.executescript(HUB_SCHEMA)
    con.commit()
    return con


def _insert_pool_rows(con: sqlite3.Connection, day: str) -> None:
    rows = [
        (day, "limit_up", "000001", "SZ", "平安银行", 11.0, 10.0, 11.0, 5e8, 2e11, 3.5, 2,
         "09:35:00", "10:10:00", 1.2e8, 1, "银行", 2, 2, "2026-12-18T15:05:00+08:00"),
        (day, "limit_up", "600000", "SH", "浦发银行", 10.5, 10.0, 10.5, 3e8, 1e11, 2.0, 1,
         "09:45:00", "09:45:00", 8.0e7, 0, "银行", 1, 1, "2026-12-18T15:05:00+08:00"),
        (day, "broken", "000002", "SZ", "万科A", 9.5, 6.2, 10.0, 2e8, 8e10, 4.0, 1,
         "09:31:00", "10:00:00", 0.0, 3, "房地产", 1, 1, "2026-12-18T15:05:00+08:00"),
        (day, "limit_down", "000003", "SZ", "PT金田A", 8.0, -10.0, 8.0, 1e7, 1e9, 1.0, 1,
         "", "", 0.0, 0, "综合", 1, 0, "2026-12-18T15:05:00+08:00"),
    ]
    con.executemany(
        """INSERT INTO hub_limit_pools
           (trade_date, pool_type, stock_code, market, stock_name, price, pct_change,
            limit_price, amount_yuan, float_market_cap, turnover_rate, board_height,
            first_board_time, last_board_time, seal_amount_yuan, open_count,
            industry, stat_days, stat_boards, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        rows,
    )


def _insert_sentiment(con: sqlite3.Connection, day: str, limit_up_count: int = 2) -> None:
    con.execute(
        """INSERT INTO hub_sentiment_daily
           (trade_date, up_count, down_count, flat_count, limit_up_count,
            limit_down_count, broken_count, blink_rate, max_board_height,
            prev_zt_avg_pct, total_amount_yi, sentiment_score, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (day, 3200, 1800, 100, limit_up_count, 1, 1, 0.3333, 2, 2.1, 12345.6, 72.5,
         "2026-12-18T15:05:00+08:00"),
    )


def _insert_snapshot(
    con: sqlite3.Connection,
    dataset: str,
    day: str,
    snapshot_id: str,
    payload: dict,
    *,
    quality: str = "complete",
    make_current: bool = True,
) -> None:
    con.execute(
        """INSERT OR REPLACE INTO hub_snapshots
           (dataset, trade_date, snapshot_id, source, available_at, quality, payload_json)
           VALUES (?,?,?,?,?,?,?)""",
        (
            dataset, day, snapshot_id, "test", "2026-12-18T15:05:00+08:00",
            quality, json.dumps(payload, ensure_ascii=False),
        ),
    )
    if make_current:
        con.execute(
            "INSERT OR REPLACE INTO hub_current(dataset, trade_date, snapshot_id) VALUES (?,?,?)",
            (dataset, day, snapshot_id),
        )


def _make_legacy_engine(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy_app.db'}")
    Base.metadata.create_all(engine)
    return engine


@contextmanager
def _legacy_scope(engine):
    session = Session(engine, expire_on_commit=False)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _forbid_akshare(monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("AKShare must not be called in --from-hub mode")

    import app.external.akshare_client as akc

    for name in (
        "fetch_limit_up_pool",
        "fetch_market_breadth",
        "fetch_previous_limit_up_performance",
    ):
        monkeypatch.setattr(akc, name, boom)
        monkeypatch.setattr(f"app.services.data_service.{name}", boom)


def _stub_pipeline_downstream(monkeypatch, *, use_instance=None):
    if use_instance is not None:
        setattr(use_instance, "_step0", lambda: "Database initialized")
        setattr(use_instance, "_step2", lambda d: "Saved 0 feature records")
        setattr(use_instance, "_step3", lambda d: "Built 0 labels")
        setattr(use_instance, "_step4", lambda d: "Skipped model training (insufficient data)")
        setattr(use_instance, "_step5", lambda d: "No predictions generated")
        setattr(use_instance, "_step6", lambda d: "No LLM recommendations generated")
        setattr(use_instance, "_step7", lambda d: "No tracking results")
        return
    from app.services.pipeline_service import PipelineService

    monkeypatch.setattr(PipelineService, "_step0", lambda self: "Database initialized")
    monkeypatch.setattr(PipelineService, "_step2", lambda self, d: "Saved 0 feature records")
    monkeypatch.setattr(PipelineService, "_step3", lambda self, d: "Built 0 labels")
    monkeypatch.setattr(PipelineService, "_step4", lambda self, d: "Skipped model training (insufficient data)")
    monkeypatch.setattr(PipelineService, "_step5", lambda self, d: "No predictions generated")
    monkeypatch.setattr(PipelineService, "_step6", lambda self, d: "No LLM recommendations generated")
    monkeypatch.setattr(PipelineService, "_step7", lambda self, d: "No tracking results")


def _run_pipeline_via_cli(tmp_path, monkeypatch, capsys, hub_db: Path, day: str = "2026-12-18"):
    import run_pipeline
    from app.services.pipeline_service import PipelineService

    legacy_engine = _make_legacy_engine(tmp_path)
    monkeypatch.setenv("SQLITE_PATH", str(hub_db))
    monkeypatch.setattr(
        "app.services.data_service.session_scope", lambda: _legacy_scope(legacy_engine)
    )
    _forbid_akshare(monkeypatch)
    _stub_pipeline_downstream(monkeypatch)
    monkeypatch.setattr(
        sys, "argv", ["run_pipeline.py", "--date", day, "--from-hub"]
    )
    exit_code = 0
    try:
        run_pipeline.main()
    except SystemExit as exc:
        exit_code = int(exc.code or 0)
    out = capsys.readouterr().out.strip().splitlines()
    payload = json.loads(out[-1])
    return payload, exit_code, legacy_engine


# ---------------------------------------------------------------------------
# H1: Go universe cache restore tests are owned by Go packages; this link test
# ensures the Python suite also exercises H1 when Go is available.
# ---------------------------------------------------------------------------

def test_h1_go_universe_cache_restore_and_persist():
    go = shutil.which("go")
    if not go:
        pytest.skip("go toolchain not available")
    proc = subprocess.run(
        [
            go, "test", "-count=1", "-run",
            "TestUniverseSaveLoad|TestRestoreUniverseCache|TestRefreshUniverse|TestSchedulerRunRestores",
            "./internal/store", "./internal/engine", "./internal/scheduler",
        ],
        cwd=str(REPO_ROOT / "server-go"),
        text=True,
        capture_output=True,
        timeout=180,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ---------------------------------------------------------------------------
# H2: hub_source + DataService + pipeline + CLI --from-hub
# ---------------------------------------------------------------------------

def test_hub_source_populated_pool_and_snapshot_id(tmp_path):
    day = "2026-12-18"
    db = tmp_path / "hub.db"
    con = _init_hub_db(db)
    _insert_pool_rows(con, day)
    _insert_sentiment(con, day, limit_up_count=2)
    _insert_snapshot(con, "limit_up", day, "lu1", {"codes": ["000001", "600000"], "is_final": True})
    _insert_snapshot(con, "daily_bars", day, "db1", {"bars": []})
    con.commit()
    con.close()
    before = db.read_bytes()

    data = load_hub_day_data(str(db), date(2026, 12, 18), snapshot_id="db1")
    df = data["limit_up_df"]
    assert list(df.columns) == LIMIT_UP_COLUMNS
    assert len(df) == 2
    by_code = {row["代码"]: row for _, row in df.iterrows()}
    assert by_code["000001"]["名称"] == "平安银行"
    assert by_code["000001"]["连板数"] == 2
    assert by_code["000001"]["封板资金"] == pytest.approx(1.2e8)
    assert by_code["000001"]["涨停统计"] == "2天2板"
    assert data["sentiment"]["up_count"] == 3200
    assert data["sentiment"]["limit_up_count"] == 2
    assert data["sentiment"]["blinked_count"] == 1
    assert data["sentiment"]["limit_down_count"] == 1
    assert data["pool_counts"]["broken"] == 1
    assert data["pool_counts"]["limit_down"] == 1
    # Read-only guarantee: file bytes untouched.
    assert db.read_bytes() == before

    with pytest.raises(HubDataUnavailableError):
        load_hub_day_data(str(db), date(2026, 12, 18), snapshot_id="missing")
    with pytest.raises(HubDataUnavailableError):
        load_hub_day_data(str(db), date(2026, 12, 19))


def test_hub_source_complete_empty_pool_via_snapshot_and_sentiment(tmp_path):
    day = "2026-12-18"
    db_snapshot = tmp_path / "empty_snapshot.db"
    con = _init_hub_db(db_snapshot)
    _insert_snapshot(
        con, "limit_up", day, "empty-1",
        {"codes": [], "items": [], "is_final": True},
    )
    con.commit()
    con.close()
    data = load_hub_day_data(str(db_snapshot), date(2026, 12, 18), snapshot_id="empty-1")
    assert data["limit_up_df"].empty
    assert list(data["limit_up_df"].columns) == LIMIT_UP_COLUMNS
    assert data["sentiment"]["limit_up_count"] == 0

    db_sentiment = tmp_path / "empty_sentiment.db"
    con = _init_hub_db(db_sentiment)
    _insert_sentiment(con, day, limit_up_count=0)
    con.commit()
    con.close()
    data2 = load_hub_day_data(str(db_sentiment), date(2026, 12, 18))
    assert data2["limit_up_df"].empty
    assert data2["sentiment"]["limit_up_count"] == 0

    # Partial/failed snapshot overrides an otherwise-empty sentiment row.
    db_partial = tmp_path / "partial.db"
    con = _init_hub_db(db_partial)
    _insert_sentiment(con, day, limit_up_count=0)
    _insert_snapshot(
        con, "limit_up", day, "bad-1", {"codes": [], "is_final": True},
        quality="partial",
    )
    con.commit()
    con.close()
    with pytest.raises(HubDataUnavailableError):
        load_hub_day_data(str(db_partial), date(2026, 12, 18))


def test_hub_source_missing_data_raises(tmp_path):
    db = tmp_path / "empty.db"
    con = _init_hub_db(db)
    con.commit()
    con.close()
    with pytest.raises(HubDataUnavailableError):
        load_hub_day_data(str(db), date(2026, 12, 18))
    with pytest.raises(HubDataUnavailableError):
        load_hub_day_data(str(tmp_path / "does-not-exist.db"), date(2026, 12, 18))


def test_pipeline_from_hub_populated_pool_zero_akshare(tmp_path, monkeypatch):
    day = "2026-12-18"
    hub_db = tmp_path / "hub.db"
    con = _init_hub_db(hub_db)
    _insert_pool_rows(con, day)
    _insert_sentiment(con, day, limit_up_count=2)
    _insert_snapshot(con, "limit_up", day, "lu1", {"codes": ["000001", "600000"], "is_final": True})
    _insert_snapshot(con, "daily_bars", day, "db1", {"bars": []})
    con.commit()
    con.close()

    legacy_engine = _make_legacy_engine(tmp_path)
    monkeypatch.setenv("SQLITE_PATH", str(hub_db))
    monkeypatch.setattr(
        "app.services.data_service.session_scope", lambda: _legacy_scope(legacy_engine)
    )
    _forbid_akshare(monkeypatch)
    _stub_pipeline_downstream(monkeypatch)

    from app.services.pipeline_service import PipelineService

    svc = PipelineService()
    result = svc.run_full_pipeline(
        date(2026, 12, 18), snapshot_id="db1", from_hub=True
    )
    assert result["overall_status"] == "success", result
    assert result["steps"][1]["status"] == "success"
    assert "Saved 2 limit-up records" in result["steps"][1]["message"]

    with Session(legacy_engine) as session:
        rows = session.query(DailyLimitUp).filter_by(trade_date=date(2026, 12, 18)).all()
        assert {r.stock_code for r in rows} == {"000001", "600000"}
        lu = next(r for r in rows if r.stock_code == "000001")
        assert lu.stock_name == "平安银行"
        assert lu.limit_up_rank == 2
        assert lu.seal_amount == pytest.approx(1.2e8)
        assert lu.sector == "银行"
        sentiment = session.query(DailySentiment).filter_by(trade_date=date(2026, 12, 18)).one()
        assert sentiment.up_count == 3200
        assert sentiment.down_count == 1800
        assert sentiment.limit_up_count == 2
        assert sentiment.limit_down_count == 1
        assert sentiment.blinked_count == 1
        assert sentiment.max_board_height == 2


def test_pipeline_from_hub_complete_empty_pool_zero_akshare(tmp_path, monkeypatch):
    day = "2026-12-18"
    hub_db = tmp_path / "hub_empty.db"
    con = _init_hub_db(hub_db)
    _insert_snapshot(con, "limit_up", day, "empty-1", {"codes": [], "is_final": True})
    con.commit()
    con.close()

    legacy_engine = _make_legacy_engine(tmp_path)
    monkeypatch.setenv("SQLITE_PATH", str(hub_db))
    monkeypatch.setattr(
        "app.services.data_service.session_scope", lambda: _legacy_scope(legacy_engine)
    )
    _forbid_akshare(monkeypatch)
    _stub_pipeline_downstream(monkeypatch)

    from app.services.pipeline_service import PipelineService

    svc = PipelineService()
    result = svc.run_full_pipeline(date(2026, 12, 18), from_hub=True)
    assert result["overall_status"] == "success", result
    assert result["steps"][1]["status"] == "success"
    with Session(legacy_engine) as session:
        assert session.query(DailyLimitUp).count() == 0
        sentiment = session.query(DailySentiment).filter_by(trade_date=date(2026, 12, 18)).one()
        assert sentiment.limit_up_count == 0


def test_pipeline_from_hub_missing_data_fails_without_akshare(tmp_path, monkeypatch):
    day = "2026-12-18"
    hub_db = tmp_path / "hub_missing.db"
    con = _init_hub_db(hub_db)
    con.commit()
    con.close()

    legacy_engine = _make_legacy_engine(tmp_path)
    monkeypatch.setenv("SQLITE_PATH", str(hub_db))
    monkeypatch.setattr(
        "app.services.data_service.session_scope", lambda: _legacy_scope(legacy_engine)
    )
    _forbid_akshare(monkeypatch)
    _stub_pipeline_downstream(monkeypatch)

    from app.services.pipeline_service import PipelineService

    svc = PipelineService()
    result = svc.run_full_pipeline(date(2026, 12, 18), from_hub=True)
    fetch_step = result["steps"][1]
    assert fetch_step["status"] == "error"
    assert "no complete published hub data" in fetch_step["message"]
    with Session(legacy_engine) as session:
        assert session.query(DailyLimitUp).count() == 0
        assert session.query(DailySentiment).count() == 0

    from app.services.data_service import DataService

    with pytest.raises(HubDataUnavailableError):
        DataService().fetch_and_save(date(2026, 12, 18), from_hub=True)


def test_run_pipeline_cli_from_hub_populated_empty_and_missing(tmp_path, monkeypatch, capsys):
    day = "2026-12-18"

    # Populated pool
    populated_dir = tmp_path / "populated"
    populated_dir.mkdir()
    hub_db = populated_dir / "hub.db"
    con = _init_hub_db(hub_db)
    _insert_pool_rows(con, day)
    _insert_sentiment(con, day, limit_up_count=2)
    con.commit()
    con.close()
    payload, code, _ = _run_pipeline_via_cli(populated_dir, monkeypatch, capsys, hub_db)
    assert code == 0
    assert payload["overall_status"] == "success"
    assert payload["steps"][1]["status"] == "success"
    assert "Saved 2 limit-up records" in payload["steps"][1]["message"]

    # Complete empty pool
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    empty_db = empty_dir / "hub.db"
    con = _init_hub_db(empty_db)
    _insert_snapshot(con, "limit_up", day, "empty-1", {"codes": [], "is_final": True})
    con.commit()
    con.close()
    payload, code, _ = _run_pipeline_via_cli(empty_dir, monkeypatch, capsys, empty_db)
    assert code == 0
    assert payload["overall_status"] == "success"
    assert payload["steps"][1]["status"] == "success"

    # Missing hub data: Step 1 explicit error, non-zero exit, zero AKShare calls.
    missing_dir = tmp_path / "missing"
    missing_dir.mkdir()
    missing_db = missing_dir / "hub.db"
    con = _init_hub_db(missing_db)
    con.commit()
    con.close()
    payload, code, _ = _run_pipeline_via_cli(missing_dir, monkeypatch, capsys, missing_db)
    assert code != 0
    assert payload["steps"][1]["status"] == "error"
    assert "no complete published hub data" in payload["steps"][1]["message"]


def test_run_pipeline_cli_forwards_from_hub_flag(tmp_path, monkeypatch, capsys):
    import run_pipeline

    calls = []

    class FakeService:
        def run_full_pipeline(self, trade_date, snapshot_id=None, from_hub=False):
            calls.append((trade_date, snapshot_id, from_hub))
            return {
                "trade_date": trade_date,
                "snapshot_id": snapshot_id,
                "overall_status": "success",
                "steps": [{"step": "Step 0: Init DB", "status": "success", "message": "ok"}],
            }

    monkeypatch.setattr(run_pipeline, "PipelineService", FakeService)
    monkeypatch.delenv("HUB_SNAPSHOT_ID", raising=False)
    monkeypatch.setattr(
        sys, "argv", ["run_pipeline.py", "--date", "2026-12-18", "--from-hub"]
    )
    run_pipeline.main()
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["overall_status"] == "success"
    assert calls == [(date(2026, 12, 18), None, True)]


# ---------------------------------------------------------------------------
# H3: single scheduler consolidation
# ---------------------------------------------------------------------------

def test_fastapi_lifespan_default_leaves_scheduler_none(tmp_path, monkeypatch):
    import app.config as app_config
    import app.models.database as database
    import app.main as main_module

    monkeypatch.delenv("ENABLE_EMBEDDED_SCHEDULER", raising=False)
    monkeypatch.setattr(app_config, "ENABLE_EMBEDDED_SCHEDULER", False)
    engine = _make_legacy_engine(tmp_path)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(main_module, "setup_logging", lambda *_a, **_k: None)

    # If any code path tries to construct APScheduler it must fail loudly.
    import apscheduler.schedulers.background as bg

    def must_not_start(*_a, **_k):
        raise AssertionError("embedded scheduler must stay disabled by default")

    monkeypatch.setattr(bg, "BackgroundScheduler", must_not_start)

    async def run():
        async with main_module.lifespan(main_module.app):
            assert main_module.app.state.scheduler is None

    asyncio.run(run())


def test_scheduler_py_default_refuses_start_and_cli_exits_nonzero(monkeypatch):
    import scheduler

    monkeypatch.delenv("ALLOW_LEGACY_SCHEDULER", raising=False)
    with pytest.raises(RuntimeError, match="scheduler.py is deprecated"):
        scheduler.start_scheduler()

    env = os.environ.copy()
    env.pop("ALLOW_LEGACY_SCHEDULER", None)
    env["SQLITE_PATH"] = str(Path("/tmp/xue15-nonused.db"))
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scheduler.py")],
        cwd=str(REPO_ROOT),
        env=env,
        text=True,
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode != 0
    combined = proc.stdout + proc.stderr
    assert "scheduler.py is deprecated" in combined


def test_hub_source_reads_go_v2_indicator_sentiment_table(tmp_path):
    from app.repository.hub_source import load_hub_day_data

    db_path = tmp_path / "integrated_hub.db"
    con = sqlite3.connect(db_path)
    try:
        con.executescript(
            """
            CREATE TABLE hub_indicator_sentiment_daily (
                trade_date TEXT NOT NULL,
                formula_version TEXT NOT NULL,
                st_scope TEXT NOT NULL,
                snapshot_id TEXT NOT NULL DEFAULT '',
                sentiment_score REAL,
                sentiment_stage TEXT NOT NULL,
                sentiment_stage_label TEXT NOT NULL,
                sentiment_quality TEXT NOT NULL,
                breadth_score REAL,
                limit_strength_score REAL,
                seal_success_score REAL,
                prev_zt_premium_score REAL,
                blink_rate REAL,
                prev_zt_avg_pct REAL,
                up_count INTEGER,
                down_count INTEGER,
                flat_count INTEGER,
                limit_up_count INTEGER,
                limit_down_count INTEGER,
                broken_count INTEGER,
                max_board_height INTEGER,
                total_amount_yi REAL,
                missing_reasons_json TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (trade_date, formula_version, st_scope)
            );
            INSERT INTO hub_indicator_sentiment_daily
                (trade_date, formula_version, st_scope, snapshot_id, sentiment_score,
                 sentiment_stage, sentiment_stage_label, sentiment_quality,
                 up_count, down_count, flat_count, limit_up_count, limit_down_count,
                 broken_count, max_board_height, total_amount_yi, updated_at)
            VALUES
                ('2026-12-18', 'market.sentiment.v2', 'include_st', 'snap-v2', 72.5,
                 'climax', '高潮', 'complete',
                 3100, 1400, 100, 0, 5, 2, 4, 9800.0, '2026-12-18T15:15:00+08:00');
            """
        )
        con.commit()
    finally:
        con.close()

    loaded = load_hub_day_data(str(db_path), date(2026, 12, 18))
    sent = loaded["sentiment"]
    assert sent["formula_version"] == "market.sentiment.v2"
    assert sent["sentiment_st_scope"] == "include_st"
    assert sent["quality"] == "complete"
    assert sent["sentiment_score"] == pytest.approx(72.5)
    assert sent["up_count"] == 3100
    assert sent["limit_up_count"] == 0
