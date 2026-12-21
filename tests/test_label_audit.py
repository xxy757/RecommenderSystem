import csv
import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "label_audit"))

from audit import RULES_VERSION, run_audit  # noqa: E402


SQLITE_SCHEMA = """
CREATE TABLE stock_features(
    trade_date TEXT, stock_code TEXT, stock_name TEXT, label INTEGER
);
CREATE TABLE track_results(
    rec_date TEXT, track_date TEXT, stock_code TEXT, stock_name TEXT,
    is_hit INTEGER, max_return REAL, close_return REAL, rec_rank INTEGER
);
CREATE TABLE daily_limit_up(trade_date TEXT, stock_code TEXT);
CREATE TABLE daily_sentiment(trade_date TEXT);
CREATE TABLE model_predictions(trade_date TEXT, stock_code TEXT, model_version TEXT);
CREATE TABLE recommendations(trade_date TEXT, stock_code TEXT);
"""


def make_sqlite(path, features=(), tracks=(), limit_up=(), sentiment=(),
                predictions=(), recommendations=()):
    con = sqlite3.connect(path)
    con.executescript(SQLITE_SCHEMA)
    con.executemany(
        "INSERT INTO stock_features VALUES(?,?,?,?)",
        [(d, c, n, label) for d, c, n, label in features],
    )
    con.executemany(
        "INSERT INTO track_results VALUES(?,?,?,?,?,?,?,?)",
        [
            (rec, trk, code, name, hit, mx, close, rank)
            for rec, trk, code, name, hit, mx, close, rank in tracks
        ],
    )
    con.executemany("INSERT INTO daily_limit_up VALUES(?,?)", limit_up)
    con.executemany("INSERT INTO daily_sentiment VALUES(?)", [(d,) for d in sentiment])
    con.executemany("INSERT INTO model_predictions VALUES(?,?,?)", predictions)
    con.executemany("INSERT INTO recommendations VALUES(?,?)", recommendations)
    con.commit()
    con.close()


def make_duckdb(path, sessions, coverage, pools):
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE sessions(trade_date DATE, n INTEGER)")
    con.execute("CREATE TABLE coverage(trade_date DATE, kind VARCHAR, records INTEGER)")
    con.execute("CREATE TABLE pools(trade_date DATE, kind VARCHAR, thscode VARCHAR, detail JSON)")
    con.executemany(
        "INSERT INTO sessions VALUES(CAST(? AS DATE), ?)",
        [(d, n) for d, n in sessions],
    )
    if coverage:
        con.executemany(
            "INSERT INTO coverage VALUES(CAST(? AS DATE), ?, ?)",
            coverage,
        )
    if pools:
        con.executemany(
            "INSERT INTO pools VALUES(CAST(? AS DATE), ?, ?, ?)",
            [(d, k, c, json.dumps({"ticker": c})) for d, k, c in pools],
        )
    con.close()


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def hash_dir(path):
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(Path(path).iterdir())
    }


def test_long_holiday_gap_break_and_complete_empty(tmp_path):
    sqlite_path = tmp_path / "app.db"
    duckdb_path = tmp_path / "market.duckdb"
    out = tmp_path / "out"

    make_sqlite(
        sqlite_path,
        features=[
            # Feb 13 -> next calendar session Feb 24 (11 calendar days, > old 10-day window)
            ("2026-02-13", "000001", "A", 0),
            # Feb 24 -> Feb 25 has missing coverage; Feb 26 is complete with a hit: must NOT skip.
            ("2026-02-24", "000002", "B", 1),
            # Feb 25 -> Feb 26 coverage says 2 but only 1 pool row (broken page): unknown.
            ("2026-02-25", "000003", "C", None),
            # Last session -> no next session: unknown, never negative.
            ("2026-02-26", "000004", "D", None),
        ],
    )
    make_duckdb(
        duckdb_path,
        sessions=[
            ("2026-02-12", 1),
            ("2026-02-13", 2),
            ("2026-02-24", 3),
            ("2026-02-25", 4),
            ("2026-02-26", 5),
        ],
        coverage=[
            ("2026-02-24", "limit-up", 0),  # complete empty pool
            # Feb 25 intentionally missing coverage
            ("2026-02-26", "limit-up", 2),  # count mismatch (broken page)
        ],
        pools=[
            ("2026-02-26", "limit-up", "000004"),
        ],
    )

    result = run_audit(sqlite_path, duckdb_path, out)
    version_dir = Path(result["output_dir"])
    rows = {(r["trade_date"], r["stock_code"]): r for r in read_csv(version_dir / "candidates.csv")}
    summary = read_json(version_dir / "summary.json")

    # Long holiday: true next session is Feb 24; complete empty pool is a real negative.
    r = rows[("2026-02-13", "000001")]
    assert r["target_session_date"] == "2026-02-24"
    assert r["coverage_status"] == "complete_empty"
    assert r["candidate_label"] == "0"
    assert r["old_rule_date"] == ""
    assert r["date_changed"] == ""  # unknown, cannot count as a wrong old date
    assert "old_rule_date_shift" not in r["attribution"]
    assert r["difference_status"] == "match"

    # Gap: Feb 25 coverage missing -> unknown, even though Feb 26 has complete hit.
    r = rows[("2026-02-24", "000002")]
    assert r["target_session_date"] == "2026-02-25"
    assert r["coverage_status"] == "missing_coverage"
    assert r["candidate_label"] == ""
    assert r["candidate_label_status"] == "unknown"
    assert r["difference_status"] == "candidate_unknown"

    # Broken page: coverage count != pool rows -> unknown, old missing stays missing.
    r = rows[("2026-02-25", "000003")]
    assert r["coverage_status"] == "coverage_count_mismatch"
    assert r["candidate_label"] == ""
    assert r["difference_status"] == "both_unlabeled_unknown"

    # Calendar exhausted -> unknown, not negative.
    r = rows[("2026-02-26", "000004")]
    assert r["coverage_status"] == "no_next_session"
    assert r["candidate_label"] == ""

    # Unknown comparison must stay blank, never false.
    r = rows[("2026-02-24", "000002")]
    assert r["date_effect"] == ""
    assert r["source_effect"] == ""

    counts = summary["counts"]
    assert counts["stock_feature_rows"] == 4
    assert counts["old_unlabeled"] == 2
    assert counts["candidate_unknown"] == 3
    assert counts["candidate_negative"] == 1
    assert counts["candidate_positive"] == 0
    assert summary["calendar"]["ok"] is True
    assert summary["inputs"]["sqlite_unchanged"] is True
    assert summary["inputs"]["duckdb_unchanged"] is True


def test_wal_old_rule_date_shift_source_effect_and_tracking_models(tmp_path):
    sqlite_path = tmp_path / "app.db"
    duckdb_path = tmp_path / "market.duckdb"
    out = tmp_path / "out"

    # Keep a live WAL connection open with auto-checkpoint disabled so rows live in -wal.
    con = sqlite3.connect(sqlite_path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.executescript(SQLITE_SCHEMA)
    con.executemany(
        "INSERT INTO stock_features VALUES(?,?,?,?)",
        [
            ("2026-05-11", "000001", "A", 1),   # old rule picks 05-13 because 05-12 absent in SQLite
            ("2026-05-11", "000002", "B", 0),
            ("2026-05-12", "000003", "C", 1),   # same date, SQLite source says 1, DuckDB says 0
            ("2026-05-12", "000004", "D", 0),   # same date, SQLite source says 0, DuckDB says 1
            ("2026-05-12", "000005", "E", None),  # previously unlabeled, candidate negative
        ],
    )
    con.executemany(
        "INSERT INTO daily_limit_up VALUES(?,?)",
        [
            ("2026-05-13", "000001"),
            ("2026-05-13", "000003"),
        ],
    )
    con.executemany(
        "INSERT INTO track_results VALUES(?,?,?,?,?,?,?,?)",
        [
            # rec 05-11 stored track_date 05-13 (old rule date), true next is 05-12
            ("2026-05-11", "2026-05-13", "000001", "A", 1, 10.0, 10.0, 1),
            # rec 05-12 stored track_date 05-13 (correct date)
            ("2026-05-12", "2026-05-13", "000004", "D", 1, 10.0, 10.0, 2),
        ],
    )
    con.executemany(
        "INSERT INTO model_predictions VALUES(?,?,?)",
        [
            ("2026-05-11", "000001", "20260513"),  # inside 05-12 + [1,180] window
            ("2026-05-12", "000003", "20240501"),  # outside every affected window
            ("2026-05-13", "000004", None),        # missing version
        ],
    )
    con.commit()

    assert Path(str(sqlite_path) + "-wal").exists()
    before_sqlite = {
        suffix: hashlib.sha256(Path(str(sqlite_path) + suffix).read_bytes()).hexdigest()
        for suffix in ("", "-wal", "-shm")
        if Path(str(sqlite_path) + suffix).exists()
    }

    make_duckdb(
        duckdb_path,
        sessions=[
            ("2026-05-08", 1),
            ("2026-05-11", 2),
            ("2026-05-12", 3),
            ("2026-05-13", 4),
        ],
        coverage=[
            ("2026-05-12", "limit-up", 2),
            ("2026-05-13", "limit-up", 1),
        ],
        pools=[
            ("2026-05-12", "limit-up", "000001"),
            ("2026-05-12", "limit-up", "000006"),
            ("2026-05-13", "limit-up", "000004"),
        ],
    )

    result = run_audit(sqlite_path, duckdb_path, out)
    version_dir = Path(result["output_dir"])
    rows = {(r["trade_date"], r["stock_code"]): r for r in read_csv(version_dir / "candidates.csv")}
    summary = read_json(version_dir / "summary.json")

    # WAL rows were visible and the source files were not modified.
    assert len(rows) == 5
    after_sqlite = {
        suffix: hashlib.sha256(Path(str(sqlite_path) + suffix).read_bytes()).hexdigest()
        for suffix in ("", "-wal", "-shm")
        if Path(str(sqlite_path) + suffix).exists()
    }
    assert before_sqlite == after_sqlite
    assert summary["inputs"]["sqlite_unchanged"] is True

    # Date shift: old rule jumps to 05-13 while true next session is 05-12.
    r = rows[("2026-05-11", "000001")]
    assert r["old_rule_date"] == "2026-05-13"
    assert r["old_rule_source"] == "daily_limit_up"
    assert r["old_rule_label"] == "1"
    assert r["target_session_date"] == "2026-05-12"
    assert r["candidate_label"] == "1"
    assert r["same_source_target_label"] == ""  # SQLite has no target rows -> unknown, not 0
    assert r["date_changed"] == "true"
    assert r["duckdb_old_date_label"] == "0"  # DuckDB pool on old date 05-13 has only 000004
    assert r["duckdb_old_date_coverage_status"] == "complete_nonempty"
    assert r["date_effect"] == "true"  # same DuckDB source: 05-13=0 -> true 05-12=1
    assert r["source_effect"] == "true"  # old SQLite label 1 vs DuckDB old-date pool 0
    assert r["old_label_vs_duckdb_old_date"] == "different"
    assert "old_rule_date_shift" in r["attribution"]
    assert "same_source_target_missing" in r["attribution"]
    assert r["old_label"] == "1"

    # Same date comparison: source differs (SQLite vs DuckDB).
    r = rows[("2026-05-12", "000003")]
    assert r["old_rule_date"] == "2026-05-13"
    assert r["target_session_date"] == "2026-05-13"
    assert r["same_source_target_label"] == "1"
    assert r["candidate_label"] == "0"
    assert r["duckdb_old_date_label"] == "0"
    assert r["source_effect"] == "true"
    assert r["date_effect"] == "false"
    assert r["sqlite_target_effect"] == "true"
    assert r["difference_status"] == "mismatch"
    assert "source_effect" in r["attribution"]

    r = rows[("2026-05-12", "000004")]
    assert r["same_source_target_label"] == "0"
    assert r["candidate_label"] == "1"
    assert r["source_effect"] == "true"

    # Unlabeled is distinct from old negative; candidate 0 is a new label not a "match".
    r = rows[("2026-05-12", "000005")]
    assert r["old_label"] == ""
    assert r["old_label_present"] == "false"
    assert r["candidate_label"] == "0"
    assert r["difference_status"] == "previously_unlabeled"
    assert summary["counts"]["old_unlabeled"] == 1
    assert summary["counts"]["previously_unlabeled"] == 1
    assert summary["counts"]["match"] == 2  # 000001 and 000002

    # Tracking date mismatch and same-date cases.
    tracks = {
        (r["rec_date"], r["stock_code"]): r
        for r in read_csv(version_dir / "tracking.csv")
    }
    t = tracks[("2026-05-11", "000001")]
    assert t["expected_next_session_date"] == "2026-05-12"
    assert t["track_date_status"] == "date_mismatch"
    assert t["candidate_pool_hit"] == "1"
    assert t["impact"] == "confirmed_wrong_track_date"
    assert t["track_date_matches_old_rule_date"] == "true"
    t = tracks[("2026-05-12", "000004")]
    assert t["track_date_status"] == "date_match"
    assert t["candidate_pool_hit"] == "1"
    assert summary["counts"]["track_date_mismatch"] == 1

    # Model/training evidence.
    models = {r["model_version"]: r for r in read_csv(version_dir / "models.csv")}
    assert models["20260513"]["evidence_status"] == "potentially_affected"
    assert "2026-05-12" in models["20260513"]["matched_affected_sample_dates"]
    assert models["20240501"]["evidence_status"] == "outside_training_windows"
    assert models["(missing)"]["evidence_status"] == "missing_model_version"
    assert "20260513" in summary["models"]["potential_affected_model_versions"]
    assert summary["training_impact"]["prediction_rows_before_model_version"] == 1
    assert models["20260513"]["prediction_rows_before_model_version"] == "1"
    assert summary["training_impact"]["affected_candidate_rows"] >= 3
    breakdown = summary["counts"]["comparison_breakdown"]
    assert breakdown["old_unlabeled_rows"] == 1
    assert breakdown["old_labeled_date_changed_rows"] == 2
    assert breakdown["old_labeled_same_date_label_changed"] == 2
    assert breakdown["old_labeled_same_date_source_changed"] == 2
    assert breakdown["old_unlabeled_candidate_known"] == 1
    assert any("not read" in text or "not read" in text.lower() for text in summary["evidence_boundaries"]) or summary["training_impact"]["evidence_boundary"]

    con.close()


def test_idempotent_rerun_and_late_backfill_keeps_old_batch(tmp_path):
    sqlite_path = tmp_path / "app.db"
    duckdb_path = tmp_path / "market.duckdb"
    out = tmp_path / "out"

    make_sqlite(
        sqlite_path,
        features=[
            ("2026-06-01", "000001", "A", None),
            ("2026-06-01", "000002", "B", 0),
        ],
        limit_up=[("2026-06-02", "000001")],
    )
    make_duckdb(
        duckdb_path,
        sessions=[("2026-06-01", 1), ("2026-06-02", 2)],
        coverage=[],
        pools=[],
    )

    first = run_audit(sqlite_path, duckdb_path, out)
    v1_dir = Path(first["output_dir"])
    assert first["reused_existing_batch"] is False
    v1_files = hash_dir(v1_dir)
    v1_rows = {
        (r["trade_date"], r["stock_code"]): r
        for r in read_csv(v1_dir / "candidates.csv")
    }
    assert v1_rows[("2026-06-01", "000001")]["candidate_label"] == ""
    assert v1_rows[("2026-06-01", "000001")]["difference_status"] == "both_unlabeled_unknown"

    # Rerun same input and same output: deterministic, reused, no overwrite.
    second = run_audit(sqlite_path, duckdb_path, out)
    assert second["audit_version"] == first["audit_version"]
    assert second["reused_existing_batch"] is True
    assert hash_dir(v1_dir) == v1_files

    # Same input, only train window parameter changes -> new independent batch.
    other_window = run_audit(sqlite_path, duckdb_path, tmp_path / "out_other_window", train_window_days=30)
    assert other_window["audit_version"] != first["audit_version"]
    assert Path(other_window["output_dir"]).parent == tmp_path / "out_other_window"

    # Late backfill changes the DuckDB snapshot -> new independent batch, old retained.
    con = duckdb.connect(str(duckdb_path))
    con.execute("INSERT INTO coverage VALUES(CAST('2026-06-02' AS DATE), 'limit-up', 1)")
    con.execute(
        "INSERT INTO pools VALUES(CAST('2026-06-02' AS DATE), 'limit-up', '000001', '{\"ticker\":\"000001\"}')"
    )
    con.close()

    third = run_audit(sqlite_path, duckdb_path, out)
    v2_dir = Path(third["output_dir"])
    assert third["audit_version"] != first["audit_version"]
    assert third["reused_existing_batch"] is False
    assert v2_dir != v1_dir
    assert hash_dir(v1_dir) == v1_files  # old batch intact
    v2_rows = {
        (r["trade_date"], r["stock_code"]): r
        for r in read_csv(v2_dir / "candidates.csv")
    }
    assert v2_rows[("2026-06-01", "000001")]["candidate_label"] == "1"
    assert v2_rows[("2026-06-01", "000002")]["candidate_label"] == "0"
    assert len([p for p in out.iterdir() if p.is_dir()]) == 2


def test_duplicate_coverage_and_incomplete_calendar_are_unknown(tmp_path):
    sqlite_path = tmp_path / "app.db"
    duckdb_path = tmp_path / "market.duckdb"
    out = tmp_path / "out"

    make_sqlite(
        sqlite_path,
        features=[("2026-07-01", "000001", "A", None)],
    )
    make_duckdb(
        duckdb_path,
        sessions=[("2026-07-01", 1), ("2026-07-02", 2)],
        coverage=[
            ("2026-07-02", "limit-up", 1),
            ("2026-07-02", "limit-up", 1),
        ],
        pools=[("2026-07-02", "limit-up", "000001")],
    )
    result = run_audit(sqlite_path, duckdb_path, out)
    row = read_csv(Path(result["output_dir"]) / "candidates.csv")[0]
    assert row["coverage_status"] == "duplicate_coverage"
    assert row["candidate_label"] == ""

    # Non-contiguous calendar n => calendar invalid; no label may be guessed.
    duckdb_path2 = tmp_path / "market2.duckdb"
    make_duckdb(
        duckdb_path2,
        sessions=[("2026-07-01", 1), ("2026-07-02", 3)],
        coverage=[("2026-07-02", "limit-up", 1)],
        pools=[("2026-07-02", "limit-up", "000001")],
    )
    result2 = run_audit(sqlite_path, duckdb_path2, tmp_path / "out2")
    summary2 = read_json(Path(result2["output_dir"]) / "summary.json")
    row2 = read_csv(Path(result2["output_dir"]) / "candidates.csv")[0]
    assert summary2["calendar"]["ok"] is False
    assert summary2["calendar"]["reason"] == "non_contiguous_session_n"
    assert row2["coverage_status"].startswith("calendar_invalid")
    assert row2["candidate_label"] == ""

    # An unrecognized/non-6-digit pool member makes the whole target pool invalid;
    # other stocks on that date must not become negative labels.
    duckdb_path3 = tmp_path / "market3.duckdb"
    make_duckdb(
        duckdb_path3,
        sessions=[("2026-07-01", 1), ("2026-07-02", 2)],
        coverage=[("2026-07-02", "limit-up", 2)],
        pools=[
            ("2026-07-02", "limit-up", "000001"),
            ("2026-07-02", "limit-up", "BAD"),
        ],
    )
    result3 = run_audit(sqlite_path, duckdb_path3, tmp_path / "out3")
    row3 = read_csv(Path(result3["output_dir"]) / "candidates.csv")[0]
    assert row3["coverage_status"] == "invalid_pool_member"
    assert row3["candidate_label"] == ""


def test_missing_required_tables_or_columns_fail_without_batch(tmp_path):
    import pytest

    # Old Go DB with only hub_watchlist, and DuckDB with empty required tables.
    old_go = tmp_path / "go.db"
    con = sqlite3.connect(old_go)
    con.execute("CREATE TABLE hub_watchlist(stock_code TEXT)")
    con.commit()
    con.close()
    duck = tmp_path / "empty-market.duckdb"
    duck_conn = duckdb.connect(str(duck))
    duck_conn.execute("CREATE TABLE sessions(trade_date DATE, n INTEGER)")
    duck_conn.execute("CREATE TABLE coverage(trade_date DATE, kind VARCHAR, records INTEGER)")
    duck_conn.execute("CREATE TABLE pools(trade_date DATE, kind VARCHAR, thscode VARCHAR, detail JSON)")
    duck_conn.close()

    out = tmp_path / "out"
    with pytest.raises(ValueError, match="stock_features"):
        run_audit(old_go, duck, out)
    assert not out.exists() or not any(p.is_dir() for p in out.iterdir())

    # Valid SQLite but DuckDB has no required tables.
    valid_sqlite = tmp_path / "app.db"
    make_sqlite(valid_sqlite, features=[("2026-05-11", "000001", "A", 0)])
    empty_duck = tmp_path / "no-tables.duckdb"
    duckdb.connect(str(empty_duck)).close()
    out2 = tmp_path / "out2"
    with pytest.raises(ValueError, match="required table"):
        run_audit(valid_sqlite, empty_duck, out2)
    assert not out2.exists() or not any(p.is_dir() for p in out2.iterdir())

    # Missing key column on stock_features also fails clearly.
    bad_cols = tmp_path / "bad-cols.db"
    con = sqlite3.connect(bad_cols)
    con.execute("CREATE TABLE stock_features(trade_date TEXT, stock_code TEXT)")
    con.commit()
    con.close()
    with pytest.raises(ValueError, match="missing required columns"):
        run_audit(bad_cols, duck, tmp_path / "out3")

    # CLI returns non-zero for the old Go DB case and publishes no batch.
    out4 = tmp_path / "out4"
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "label_audit" / "audit.py"),
            "--sqlite",
            str(old_go),
            "--duckdb",
            str(duck),
            "--output",
            str(out4),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        env={**__import__("os").environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert proc.returncode != 0
    assert "stock_features" in proc.stderr
    assert not out4.exists() or not any(p.is_dir() for p in out4.iterdir())


def test_cli_explicit_paths_and_versioned_output(tmp_path):
    sqlite_path = tmp_path / "app.db"
    duckdb_path = tmp_path / "market.duckdb"
    out = tmp_path / "out"

    make_sqlite(
        sqlite_path,
        features=[("2026-08-03", "000001", "A", 1)],
        limit_up=[("2026-08-04", "000001")],
    )
    make_duckdb(
        duckdb_path,
        sessions=[("2026-08-03", 1), ("2026-08-04", 2)],
        coverage=[("2026-08-04", "limit-up", 1)],
        pools=[("2026-08-04", "limit-up", "000001")],
    )

    env = dict(**__import__("os").environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "label_audit" / "audit.py"),
            "--sqlite",
            str(sqlite_path),
            "--duckdb",
            str(duckdb_path),
            "--output",
            str(out),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["rules_version"] == RULES_VERSION
    assert payload["stock_feature_rows"] == 1
    assert payload["match"] == 1
    version_dir = Path(payload["output_dir"])
    assert version_dir.parent == out
    for name in ("summary.json", "candidates.csv", "differences.csv", "tracking.csv", "models.csv"):
        assert (version_dir / name).is_file()

    # Required arguments are enforced.
    missing = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "label_audit" / "audit.py")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        env=env,
    )
    assert missing.returncode != 0
