"""XUE-25 P3 pipeline isolation, snapshot gate and CLI protocol tests (offline only)."""

import json
import os
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from app.services.pipeline_service import PipelineService


def stub_all_success(svc: PipelineService, calls: list | None = None):
    calls = calls if calls is not None else []

    def mark(name, value):
        def fn(_d):
            calls.append(name)
            return value
        return fn

    def mark0():
        calls.append("init")
        return "Database initialized"

    svc._step0 = mark0
    svc.data_service.fetch_and_save = mark("fetch", {"limit_up_count": 2, "failed_tasks": []})
    svc.feature_service.compute_and_save = mark("features", 2)
    svc.label_service.build_labels_for_pipeline = mark("labels", 1)
    svc.train_service.train = mark("train", {"auc": 0.7, "precision": 0.5, "precision_at_3": 0.5, "precision_at_5": 0.4, "n_samples": 20})
    svc.predict_service.predict_and_save = mark("predict", 2)
    svc.llm_service.recommend = mark("llm", [{"rank": 1, "stock_code": "000001", "stock_name": "A"}])
    svc.track_service.track_yesterday = mark("track", 1)
    return calls


def test_all_success_reports_success():
    svc = PipelineService()
    calls = stub_all_success(svc)
    result = svc.run_full_pipeline(date(2026, 12, 18))
    assert result["overall_status"] == "success"
    assert all(s["status"] == "success" for s in result["steps"])
    assert len(calls) == 8


def test_failed_fetch_blocks_dependents_but_tracks():
    svc = PipelineService()
    calls = []
    stub_all_success(svc, calls)

    def boom(_d):
        calls.append("fetch")
        raise RuntimeError("source unavailable")

    svc.data_service.fetch_and_save = boom
    result = svc.run_full_pipeline(date(2026, 12, 18))
    statuses = {s["step"].split(":")[0]: s["status"] for s in result["steps"]}
    assert statuses["Step 1"] == "error"
    for n in (2, 3, 4, 5, 6):
        assert statuses[f"Step {n}"] == "blocked"
    assert statuses["Step 7"] == "success"
    assert result["overall_status"] == "partial"
    assert "features" not in calls and "predict" not in calls and "llm" not in calls
    assert "track" in calls


def test_partial_fetch_is_explicit_and_blocks_features():
    svc = PipelineService()
    stub_all_success(svc)
    svc.data_service.fetch_and_save = lambda _d: {"limit_up_count": 1, "failed_tasks": ["market_breadth"]}
    result = svc.run_full_pipeline(date(2026, 12, 18))
    assert result["steps"][1]["status"] == "partial"
    assert result["steps"][2]["status"] == "blocked"
    assert result["overall_status"] == "partial"


def test_train_skip_allows_earlier_model_but_train_error_blocks():
    svc = PipelineService()
    calls = stub_all_success(svc)
    svc.train_service.train = lambda _d: None
    result = svc.run_full_pipeline(date(2026, 12, 18))
    assert result["steps"][4]["status"] == "skipped"
    assert result["steps"][5]["status"] == "success"
    assert "predict" in calls and "llm" in calls
    assert result["overall_status"] == "success"

    svc = PipelineService()
    calls = stub_all_success(svc)
    svc.train_service.train = lambda _d: (_ for _ in ()).throw(RuntimeError("train failed"))
    result = svc.run_full_pipeline(date(2026, 12, 18))
    assert result["steps"][4]["status"] == "error"
    assert result["steps"][5]["status"] == "blocked"
    assert result["steps"][6]["status"] == "blocked"
    assert "predict" not in calls and "llm" not in calls
    assert result["overall_status"] == "partial"


def test_no_predictions_skipped_and_blocks_llm():
    svc = PipelineService()
    calls = stub_all_success(svc)
    svc.predict_service.predict_and_save = lambda _d: 0
    result = svc.run_full_pipeline(date(2026, 12, 18))
    assert result["steps"][5]["status"] == "skipped"
    assert result["steps"][6]["status"] == "blocked"
    assert "llm" not in calls
    assert result["overall_status"] == "partial"


def _make_snapshot_db(path: Path, *, trade_date="2026-12-18", snapshot_id="db1", quality="complete", current="db1"):
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS hub_snapshots(
          dataset TEXT NOT NULL, trade_date TEXT NOT NULL, snapshot_id TEXT NOT NULL,
          source TEXT NOT NULL, available_at TEXT NOT NULL, quality TEXT NOT NULL,
          payload_json TEXT NOT NULL, PRIMARY KEY(dataset, trade_date, snapshot_id));
        CREATE TABLE IF NOT EXISTS hub_current(
          dataset TEXT NOT NULL, trade_date TEXT NOT NULL, snapshot_id TEXT NOT NULL,
          PRIMARY KEY(dataset, trade_date));
    """)
    payload = json.dumps({"bars": [["000001", 10, 11, 9, 10.5, 1000, 10500]]})
    con.execute("INSERT INTO hub_snapshots VALUES(?,?,?,?,?,?,?)",
                ("daily_bars", trade_date, snapshot_id, "test", "2026-12-18T15:05:00+08:00", quality, payload))
    con.execute("INSERT INTO hub_current VALUES(?,?,?)", ("daily_bars", trade_date, current))
    con.commit()
    con.close()


def test_snapshot_gate_accepts_same_current_complete_and_rejects_others(tmp_path, monkeypatch):
    db = tmp_path / "hub.db"
    _make_snapshot_db(db)
    monkeypatch.setenv("SQLITE_PATH", str(db))
    svc = PipelineService()
    calls = stub_all_success(svc)
    result = svc.run_full_pipeline(date(2026, 12, 18), snapshot_id="db1")
    assert result["overall_status"] == "success"
    assert result["snapshot_id"] == "db1"
    assert len(calls) == 8

    # Wrong date, wrong id, or non-complete quality must fail before any step.
    for sid, day in [("db1", date(2026, 12, 17)), ("other", date(2026, 12, 18))]:
        svc = PipelineService()
        calls = stub_all_success(svc)
        result = svc.run_full_pipeline(day, snapshot_id=sid)
        assert result["overall_status"] == "error"
        assert result["steps"][0]["step"] == "Snapshot Validation"
        assert calls == []

    db2 = tmp_path / "partial.db"
    _make_snapshot_db(db2, snapshot_id="db2", quality="partial", current="db2")
    monkeypatch.setenv("SQLITE_PATH", str(db2))
    svc = PipelineService()
    calls = stub_all_success(svc)
    result = svc.run_full_pipeline(date(2026, 12, 18), snapshot_id="db2")
    assert result["overall_status"] == "error"
    assert calls == []


def test_cli_main_emits_machine_json_for_partial(tmp_path, monkeypatch, capsys):
    import run_pipeline

    class FakeService:
        def run_full_pipeline(self, trade_date, snapshot_id=None):
            return {
                "trade_date": trade_date,
                "snapshot_id": snapshot_id,
                "overall_status": "partial",
                "steps": [
                    {"step": "Step 0: Init DB", "status": "success", "message": "ok"},
                    {"step": "Step 1: Fetch", "status": "partial", "message": "partial"},
                    {"step": "Step 6: LLM", "status": "blocked", "message": "blocked"},
                ],
            }

    monkeypatch.setattr(run_pipeline, "PipelineService", FakeService)
    monkeypatch.setenv("HUB_SNAPSHOT_ID", "db1")
    monkeypatch.setattr(sys, "argv", ["run_pipeline.py", "--date", "2026-12-18"])
    run_pipeline.main()
    out = capsys.readouterr().out.strip().splitlines()
    payload = json.loads(out[-1])
    assert payload["overall_status"] == "partial"
    assert payload["snapshot_id"] == "db1"
    assert payload["steps"][1]["status"] == "partial"


def test_cli_subprocess_rejects_unknown_snapshot_without_network(tmp_path):
    db = tmp_path / "empty.db"
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE hub_snapshots(dataset TEXT NOT NULL, trade_date TEXT NOT NULL, snapshot_id TEXT NOT NULL,
          source TEXT NOT NULL, available_at TEXT NOT NULL, quality TEXT NOT NULL, payload_json TEXT NOT NULL,
          PRIMARY KEY(dataset, trade_date, snapshot_id));
        CREATE TABLE hub_current(dataset TEXT NOT NULL, trade_date TEXT NOT NULL, snapshot_id TEXT NOT NULL,
          PRIMARY KEY(dataset, trade_date));
    """)
    con.close()
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["SQLITE_PATH"] = str(db)
    env["HUB_SNAPSHOT_ID"] = "missing"
    proc = subprocess.run(
        [sys.executable, str(root / "run_pipeline.py"), "--date", "2026-12-18"],
        cwd=root, env=env, text=True, capture_output=True, timeout=60,
    )
    assert proc.returncode != 0
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["overall_status"] == "error"
    assert payload["steps"][0]["step"] == "Snapshot Validation"


def test_cli_real_entry_with_valid_snapshot_protocol(tmp_path):
    db = tmp_path / "hub.db"
    _make_snapshot_db(db)
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["SQLITE_PATH"] = str(db)
    code = """
import sys
sys.path.insert(0, %r)
import run_pipeline
from app.services.pipeline_service import PipelineService
PipelineService._step0 = lambda self: "Database initialized"
PipelineService._step1 = lambda self, d: "Saved 1 limit-up records"
PipelineService._step2 = lambda self, d: "Saved 1 feature records"
PipelineService._step3 = lambda self, d: "Built 1 labels"
PipelineService._step4 = lambda self, d: "Model trained: AUC=0.7000"
PipelineService._step5 = lambda self, d: "Saved 1 predictions"
PipelineService._step6 = lambda self, d: "Received 1 LLM recommendations"
PipelineService._step7 = lambda self, d: "Saved 1 tracking results"
sys.argv = ["run_pipeline.py", "--date", "2026-12-18", "--snapshot-id", "db1"]
run_pipeline.main()
""" % str(root)
    proc = subprocess.run([sys.executable, "-c", code], cwd=root, env=env, text=True, capture_output=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["overall_status"] == "success"
    assert payload["snapshot_id"] == "db1"
    assert payload["trade_date"] == "2026-12-18"
    assert len(payload["steps"]) == 8
    assert all(s["status"] == "success" for s in payload["steps"])
