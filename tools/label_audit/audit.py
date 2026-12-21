"""Read-only label/tracking audit (XUE-24).

The audit reads an explicit SQLite snapshot and an explicit DuckDB market
history database, and writes an independent, immutable candidate batch into an
explicit output directory.  It never writes to the input databases, never
reads model artifacts, and never treats missing coverage as a negative label.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import duckdb

RULES_VERSION = "xue-24.label-audit.v1"
OLD_LOOKAHEAD_DAYS = 10
DEFAULT_TRAIN_WINDOW_DAYS = 180

SQLITE_SIDECARS = ("", "-wal", "-shm", "-journal")
SQLITE_TABLES = (
    "stock_features",
    "track_results",
    "daily_limit_up",
    "daily_sentiment",
    "model_predictions",
    "recommendations",
)

EVIDENCE_BOUNDARIES = [
    "Original SQLite/DuckDB inputs are never opened for writing; SQLite is read from a temporary copy including WAL/SHM sidecars and source file hashes are verified unchanged.",
    "Candidate labels use only DuckDB sessions+coverage+pools; incomplete or missing coverage yields null/unknown and is never converted to a negative (0) label.",
    "Complete sessions determine T+1; audit never jumps over a calendar session or beyond the calendar even when the next session has no coverage.",
    "Old labels, track_results, recommendations and model files are not modified; outputs are a separate versioned candidate batch in the explicit output directory.",
    "Model training impact is inferred only from the current rolling-train calendar window and model_versions present in model_predictions; historical training membership, label availability at training time, and which model file was actually loaded cannot be proven from these inputs.",
    "track_results audit reports date alignment and limit-up pool membership evidence only; price-based is_hit/returns are not recomputed offline.",
    "Missing labels are reported separately from negative labels; previously unlabeled rows are not treated as old negatives.",
]


# ---------------------------------------------------------------------------
# Basic helpers
# ---------------------------------------------------------------------------


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _sqlite_file_hashes(db_path: Path) -> dict[str, Optional[str]]:
    """Hash the main SQLite file and any WAL/SHM/journal sidecars."""
    result: dict[str, Optional[str]] = {}
    for suffix in SQLITE_SIDECARS:
        path = Path(str(db_path) + suffix)
        key = suffix[1:] if suffix else "main"
        result[key] = _hash_file(path) if path.is_file() else None
    return result


def _parse_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    text = text.split("T", 1)[0].split(" ", 1)[0]
    if re.fullmatch(r"\d{8}", text):
        return date(int(text[:4]), int(text[4:6]), int(text[6:8]))
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _iso(value: Optional[date]) -> str:
    return value.isoformat() if value is not None else ""


def _normalize_code(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    text = text.split(".", 1)[0].strip()
    if text.isdigit() and len(text) < 6:
        text = text.zfill(6)
    return text


def _normalize_kind(value: Any) -> str:
    return str(value).strip().lower().replace("_", "-") if value is not None else ""


def _parse_model_version(value: Any) -> Optional[date]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d{8}", text):
        return _parse_date(text)
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return _parse_date(text)
    match = re.search(r"(\d{8})", text)
    if match:
        return _parse_date(match.group(1))
    return None


def _bool_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _csv_text(rows: list[dict[str, Any]], fieldnames: list[str]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: _bool_text(row.get(key)) for key in fieldnames})
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# SQLite snapshot reading (WAL-safe, source never modified)
# ---------------------------------------------------------------------------


def _sqlite_table_columns(conn: sqlite3.Connection) -> dict[str, list[str]]:
    tables: dict[str, list[str]] = {}
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')"
    ).fetchall()
    for (name,) in rows:
        info = conn.execute(f'PRAGMA table_info("{name}")').fetchall()
        tables[name] = [row[1] for row in info]
    return tables


def _fetch_columns(
    conn: sqlite3.Connection,
    table: str,
    requested: list[str],
) -> list[dict[str, Any]]:
    columns = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
    selected = [col for col in requested if col in columns]
    if not selected:
        return []
    sql = "SELECT " + ", ".join(f'"{col}"' for col in selected) + f' FROM "{table}"'
    rows = conn.execute(sql).fetchall()
    return [dict(zip(selected, row)) for row in rows]


def _read_sqlite_snapshot(
    sqlite_path: Path,
    temp_dir: Path,
) -> tuple[dict[str, Any], dict[str, Optional[str]], dict[str, Optional[str]], str]:
    """Copy SQLite (with WAL sidecars) to a temp directory and read it."""
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"SQLite input not found: {sqlite_path}")

    before_hashes = _sqlite_file_hashes(sqlite_path)
    copy_path = temp_dir / sqlite_path.name
    for suffix in SQLITE_SIDECARS:
        source = Path(str(sqlite_path) + suffix)
        if source.is_file():
            shutil.copyfile(source, Path(str(copy_path) + suffix))

    missing_tables: list[str] = []
    result: dict[str, Any] = {
        "features": [],
        "tracks": [],
        "limit_up_by_date": {},
        "sentiment_dates": set(),
        "predictions": [],
        "recommendation_count": 0,
        "table_presence": {},
        "missing_tables": missing_tables,
    }
    conn = sqlite3.connect(str(copy_path))
    try:
        conn.row_factory = sqlite3.Row
        tables = _sqlite_table_columns(conn)
        for name in SQLITE_TABLES:
            result["table_presence"][name] = name in tables
            if name not in tables:
                missing_tables.append(name)

        if "stock_features" not in tables:
            raise ValueError("SQLite missing required table: stock_features")
        feature_cols = set(tables["stock_features"])
        missing_feature_cols = {"trade_date", "stock_code", "label"} - feature_cols
        if missing_feature_cols:
            raise ValueError(
                "stock_features missing required columns: "
                + ", ".join(sorted(missing_feature_cols))
            )
        if "stock_features" in tables:
            cols = feature_cols
            requested = ["trade_date", "stock_code", "stock_name", "label"]
            if "id" in cols:
                requested.append("id")
            raw_features = _fetch_columns(conn, "stock_features", requested)
            for index, row in enumerate(raw_features):
                result["features"].append(
                    {
                        "trade_date": _parse_date(row.get("trade_date")),
                        "stock_code": _normalize_code(row.get("stock_code")),
                        "stock_name": row.get("stock_name") or "",
                        "old_label": row.get("label"),
                        "row_order": row.get("id", index),
                    }
                )

        if "track_results" in tables:
            requested = [
                "rec_date",
                "track_date",
                "stock_code",
                "stock_name",
                "is_hit",
                "max_return",
                "close_return",
                "open_price",
                "high_price",
                "close_price",
                "rec_rank",
            ]
            for row in _fetch_columns(conn, "track_results", requested):
                result["tracks"].append(
                    {
                        "rec_date": _parse_date(row.get("rec_date")),
                        "track_date": _parse_date(row.get("track_date")),
                        "stock_code": _normalize_code(row.get("stock_code")),
                        "stock_name": row.get("stock_name") or "",
                        "is_hit": row.get("is_hit"),
                        "max_return": row.get("max_return"),
                        "close_return": row.get("close_return"),
                        "rec_rank": row.get("rec_rank"),
                    }
                )

        if "daily_limit_up" in tables:
            rows = _fetch_columns(conn, "daily_limit_up", ["trade_date", "stock_code"])
            limit_map: dict[date, set[str]] = defaultdict(set)
            for row in rows:
                day = _parse_date(row.get("trade_date"))
                code = _normalize_code(row.get("stock_code"))
                if day is not None and code:
                    limit_map[day].add(code)
            result["limit_up_by_date"] = dict(limit_map)

        if "daily_sentiment" in tables:
            rows = _fetch_columns(conn, "daily_sentiment", ["trade_date"])
            result["sentiment_dates"] = {
                day
                for row in rows
                if (day := _parse_date(row.get("trade_date"))) is not None
            }

        if "model_predictions" in tables:
            rows = _fetch_columns(
                conn,
                "model_predictions",
                ["trade_date", "stock_code", "model_version"],
            )
            for row in rows:
                result["predictions"].append(
                    {
                        "trade_date": _parse_date(row.get("trade_date")),
                        "stock_code": _normalize_code(row.get("stock_code")),
                        "model_version": row.get("model_version"),
                    }
                )

        if "recommendations" in tables:
            rows = _fetch_columns(conn, "recommendations", ["trade_date", "stock_code"])
            result["recommendation_count"] = len(rows)
    finally:
        conn.close()

    after_hashes = _sqlite_file_hashes(sqlite_path)
    if after_hashes != before_hashes:
        raise RuntimeError("SQLite source files changed during read-only audit")

    return result, before_hashes, after_hashes, str(sqlite_path)


# ---------------------------------------------------------------------------
# DuckDB snapshot reading
# ---------------------------------------------------------------------------


def _read_duckdb_snapshot(
    duckdb_path: Path,
) -> tuple[dict[str, Any], str, str]:
    if not duckdb_path.is_file():
        raise FileNotFoundError(f"DuckDB input not found: {duckdb_path}")

    before_hash = _hash_file(duckdb_path)
    result: dict[str, Any] = {
        "session_rows": [],
        "coverage_rows": [],
        "pool_rows": [],
        "table_presence": {},
        "columns": {},
    }
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    try:
        table_rows = connection.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
        ).fetchall()
        tables = {row[0] for row in table_rows}
        for name in ("sessions", "coverage", "pools"):
            result["table_presence"][name] = name in tables
            if name not in tables:
                raise ValueError(f"DuckDB missing required table: {name}")
            desc = connection.execute(f'DESCRIBE "{name}"').fetchall()
            result["columns"][name] = [row[0] for row in desc]

        required_columns = {
            "sessions": {"trade_date", "n"},
            "coverage": {"trade_date", "kind", "records"},
            "pools": {"trade_date", "kind"},
        }
        for name, required in required_columns.items():
            missing = required - set(result["columns"][name])
            if missing:
                raise ValueError(
                    f"DuckDB table {name} missing required columns: "
                    + ", ".join(sorted(missing))
                )
        if not ({"thscode", "detail"} & set(result["columns"]["pools"])):
            raise ValueError("DuckDB table pools requires thscode or detail column")

        if "sessions" in tables:
            result["session_rows"] = connection.execute(
                'SELECT trade_date, n FROM "sessions"'
            ).fetchall()

        if "coverage" in tables:
            result["coverage_rows"] = connection.execute(
                'SELECT trade_date, kind, records FROM "coverage"'
            ).fetchall()

        if "pools" in tables:
            cols = set(result["columns"]["pools"])
            if "trade_date" not in cols or "kind" not in cols:
                raise ValueError("pools requires trade_date and kind columns")
            if "thscode" in cols and "detail" in cols:
                rows = connection.execute(
                    'SELECT trade_date, kind, thscode, CAST(detail AS VARCHAR) FROM "pools"'
                ).fetchall()
            elif "thscode" in cols:
                rows = connection.execute(
                    'SELECT trade_date, kind, thscode, NULL FROM "pools"'
                ).fetchall()
            elif "detail" in cols:
                rows = connection.execute(
                    'SELECT trade_date, kind, NULL, CAST(detail AS VARCHAR) FROM "pools"'
                ).fetchall()
            else:
                rows = connection.execute(
                    'SELECT trade_date, kind, NULL, NULL FROM "pools"'
                ).fetchall()
            result["pool_rows"] = rows
    finally:
        connection.close()

    after_hash = _hash_file(duckdb_path)
    if before_hash != after_hash:
        raise RuntimeError("DuckDB source file changed during read-only audit")

    return result, before_hash, after_hash


# ---------------------------------------------------------------------------
# Audit computations
# ---------------------------------------------------------------------------


def _build_calendar(session_rows: list[tuple[Any, Any]]) -> dict[str, Any]:
    sessions: list[tuple[int, date]] = []
    invalid_reason: Optional[str] = None
    for raw_date, raw_n in session_rows:
        day = _parse_date(raw_date)
        try:
            number = int(raw_n)
        except (TypeError, ValueError):
            number = None
        if day is None or number is None:
            invalid_reason = "invalid_session_row"
            break
        sessions.append((number, day))

    if not session_rows:
        invalid_reason = "missing_or_empty_sessions"
    elif invalid_reason is None:
        sessions.sort(key=lambda item: item[0])
        dates = [day for _, day in sessions]
        numbers = [number for number, _ in sessions]
        if len(set(dates)) != len(dates):
            invalid_reason = "duplicate_session_date"
        elif len(set(numbers)) != len(numbers):
            invalid_reason = "duplicate_session_n"
        elif dates != sorted(dates):
            invalid_reason = "session_n_date_order_mismatch"
        elif any(numbers[i] != numbers[i - 1] + 1 for i in range(1, len(numbers))):
            invalid_reason = "non_contiguous_session_n"

    if invalid_reason:
        return {
            "ok": False,
            "reason": invalid_reason,
            "sessions": [],
            "by_date": {},
            "n_by_date": {},
            "next_by_date": {},
            "count": len(session_rows),
        }

    by_date = {day: number for number, day in sessions}
    next_by_date = {
        sessions[i][1]: sessions[i + 1][1] for i in range(len(sessions) - 1)
    }
    return {
        "ok": True,
        "reason": None,
        "sessions": sessions,
        "by_date": by_date,
        "n_by_date": by_date,
        "next_by_date": next_by_date,
        "count": len(sessions),
        "min_date": sessions[0][1],
        "max_date": sessions[-1][1],
    }


def _pool_member_code(value: Any) -> Optional[str]:
    """Return a recognized 6-digit code, or None when the pool member is invalid."""
    if value is None:
        return None
    text = str(value).strip().split(".", 1)[0].strip()
    return text if re.fullmatch(r"\d{6}", text) else None


def _normalize_duckdb_data(
    snapshot: dict[str, Any],
) -> tuple[dict[date, list[Any]], dict[date, list[str]], set[date]]:
    coverage: dict[tuple[date, str], list[Any]] = defaultdict(list)
    for raw_date, raw_kind, records in snapshot["coverage_rows"]:
        day = _parse_date(raw_date)
        kind = _normalize_kind(raw_kind)
        if day is not None and kind:
            coverage[(day, kind)].append(records)

    pools: dict[tuple[date, str], list[str]] = defaultdict(list)
    invalid_pool_dates: set[date] = set()
    for raw_date, raw_kind, raw_code, raw_detail in snapshot["pool_rows"]:
        day = _parse_date(raw_date)
        kind = _normalize_kind(raw_kind)
        if day is None or not kind:
            continue
        code: Optional[str] = None
        if raw_code is not None and str(raw_code).strip():
            code = _pool_member_code(raw_code)
        if code is None and raw_detail:
            try:
                detail = json.loads(raw_detail)
                if isinstance(detail, dict):
                    code = _pool_member_code(
                        detail.get("ticker")
                        or detail.get("thscode")
                        or detail.get("code")
                    )
            except (TypeError, ValueError, json.JSONDecodeError):
                code = None
        if code is None:
            if kind == "limit-up":
                invalid_pool_dates.add(day)
            continue
        pools[(day, kind)].append(code)

    coverage_by_date: dict[date, list[Any]] = defaultdict(list)
    for (day, kind), values in coverage.items():
        if kind == "limit-up":
            coverage_by_date[day].extend(values)
    pools_by_date: dict[date, list[str]] = defaultdict(list)
    for (day, kind), values in pools.items():
        if kind == "limit-up":
            pools_by_date[day].extend(values)
    return dict(coverage_by_date), dict(pools_by_date), invalid_pool_dates


def _resolve_target(
    target_date: Optional[date],
    coverage_by_date: dict[date, list[Any]],
    pools_by_date: dict[date, list[str]],
    invalid_pool_dates: Optional[set[date]] = None,
) -> dict[str, Any]:
    if target_date is None:
        return {
            "target_date": None,
            "status": "no_next_session",
            "complete": False,
            "codes": set(),
            "records": None,
            "pools_count": None,
            "reason": "no next calendar session",
        }

    if invalid_pool_dates and target_date in invalid_pool_dates:
        return {
            "target_date": target_date,
            "status": "invalid_pool_member",
            "complete": False,
            "codes": set(),
            "records": None,
            "pools_count": len(pools_by_date.get(target_date, [])),
            "reason": "pool contains an unrecognized or non-6-digit stock code",
        }

    entries = coverage_by_date.get(target_date, [])
    codes_list = pools_by_date.get(target_date, [])
    if not entries:
        return {
            "target_date": target_date,
            "status": "missing_coverage",
            "complete": False,
            "codes": set(),
            "records": None,
            "pools_count": len(codes_list),
            "reason": "no limit-up coverage row for target session",
        }
    if len(entries) > 1:
        return {
            "target_date": target_date,
            "status": "duplicate_coverage",
            "complete": False,
            "codes": set(),
            "records": None,
            "pools_count": len(codes_list),
            "reason": "multiple limit-up coverage rows for target session",
        }
    raw_records = entries[0]
    try:
        records = int(raw_records)
    except (TypeError, ValueError):
        records = None
    if records is None or records < 0:
        return {
            "target_date": target_date,
            "status": "invalid_coverage_records",
            "complete": False,
            "codes": set(),
            "records": raw_records,
            "pools_count": len(codes_list),
            "reason": "invalid coverage record count",
        }

    unique_codes = set(codes_list)
    if records == 0:
        if len(codes_list) == 0:
            return {
                "target_date": target_date,
                "status": "complete_empty",
                "complete": True,
                "codes": set(),
                "records": 0,
                "pools_count": 0,
                "reason": "complete empty limit-up pool",
            }
        return {
            "target_date": target_date,
            "status": "pools_without_coverage",
            "complete": False,
            "codes": set(),
            "records": 0,
            "pools_count": len(codes_list),
            "reason": "pool rows exist although coverage records=0",
        }

    if len(codes_list) == 0:
        return {
            "target_date": target_date,
            "status": "coverage_positive_but_no_pools",
            "complete": False,
            "codes": set(),
            "records": records,
            "pools_count": 0,
            "reason": "coverage says positive but pool rows are missing",
        }
    if len(codes_list) != records:
        return {
            "target_date": target_date,
            "status": "coverage_count_mismatch",
            "complete": False,
            "codes": set(),
            "records": records,
            "pools_count": len(codes_list),
            "reason": f"coverage records={records} != pool rows={len(codes_list)}",
        }
    if len(unique_codes) != len(codes_list):
        return {
            "target_date": target_date,
            "status": "duplicate_pool_members",
            "complete": False,
            "codes": set(),
            "records": records,
            "pools_count": len(codes_list),
            "reason": "duplicate stock codes in target pool",
        }
    return {
        "target_date": target_date,
        "status": "complete_nonempty",
        "complete": True,
        "codes": unique_codes,
        "records": records,
        "pools_count": len(codes_list),
        "reason": "complete limit-up pool coverage",
    }


def _pool_member_label(code: str, info: dict[str, Any]) -> Optional[int]:
    if not info.get("complete"):
        return None
    if info["status"] == "complete_empty":
        return 0
    return 1 if code in info["codes"] else 0


def _old_rule_for_date(
    sample_date: date,
    limit_up_by_date: dict[date, set[str]],
    sentiment_dates: set[date],
) -> tuple[Optional[date], Optional[str], str]:
    """Reproduce app.utils.trade_date.get_next_trading_day exactly."""
    for offset in range(1, OLD_LOOKAHEAD_DAYS + 1):
        candidate = sample_date + timedelta(days=offset)
        if candidate in limit_up_by_date:
            return candidate, "daily_limit_up", "first_recorded_limit_up_within_10_calendar_days"
    for offset in range(1, OLD_LOOKAHEAD_DAYS + 1):
        candidate = sample_date + timedelta(days=offset)
        if candidate in sentiment_dates:
            return candidate, "daily_sentiment", "first_recorded_sentiment_within_10_calendar_days"
    return None, None, "no_recorded_day_within_10_calendar_days"


def _old_rule_label(
    code: str,
    old_rule_date: Optional[date],
    old_rule_source: Optional[str],
    limit_up_by_date: dict[date, set[str]],
) -> tuple[Optional[int], Optional[str]]:
    if old_rule_date is None:
        return None, "old_rule_no_date"
    if old_rule_date in limit_up_by_date:
        return (
            1 if code in limit_up_by_date[old_rule_date] else 0,
            f"sqlite_daily_limit_up@{old_rule_date.isoformat()}",
        )
    if old_rule_source == "daily_sentiment":
        # Old code called get_limit_up_codes on a sentiment-only date: empty -> 0.
        return 0, f"sqlite_daily_limit_up_empty_at_sentiment_date@{old_rule_date.isoformat()}"
    return None, "old_rule_date_without_limit_up_rows"


def _same_source_target_label(
    code: str,
    target_date: Optional[date],
    limit_up_by_date: dict[date, set[str]],
) -> tuple[Optional[int], Optional[str]]:
    if target_date is None:
        return None, "no_target_session"
    if target_date in limit_up_by_date:
        return (
            1 if code in limit_up_by_date[target_date] else 0,
            f"sqlite_daily_limit_up@{target_date.isoformat()}",
        )
    # A missing target date in SQLite is unknown, never an implicit empty pool.
    return None, "sqlite_no_rows_at_target_date_unknown"


def _compare_state(left: Optional[int], right: Optional[int]) -> str:
    if left is None or right is None:
        return "unknown"
    return "match" if left == right else "different"


def _tristate_diff(left: Optional[int], right: Optional[int]) -> Optional[bool]:
    if left is None or right is None:
        return None
    return left != right


def _difference_status(old_label: Optional[int], candidate_label: Optional[int]) -> str:
    if old_label is None:
        return "both_unlabeled_unknown" if candidate_label is None else "previously_unlabeled"
    if candidate_label is None:
        return "candidate_unknown"
    return "match" if old_label == candidate_label else "mismatch"


def _summarize_training_impact(
    candidate_rows: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    train_window_days: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    affected_rows = [
        row
        for row in candidate_rows
        if row["old_label"] != row["candidate_label"]
    ]

    per_date: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for row in affected_rows:
        sample_date = row["_sample_date"]
        if sample_date is not None:
            per_date[sample_date].append(row)

    windows: list[dict[str, Any]] = []
    for sample_date in sorted(per_date):
        start = sample_date + timedelta(days=1)
        end = sample_date + timedelta(days=train_window_days)
        windows.append(
            {
                "sample_trade_date": sample_date.isoformat(),
                "affected_rows": len(per_date[sample_date]),
                "test_date_start": start.isoformat(),
                "test_date_end": end.isoformat(),
            }
        )

    for row in candidate_rows:
        sample_date = row["_sample_date"]
        if sample_date is not None and row["old_label"] != row["candidate_label"]:
            row["potential_train_test_date_start"] = (
                sample_date + timedelta(days=1)
            ).isoformat()
            row["potential_train_test_date_end"] = (
                sample_date + timedelta(days=train_window_days)
            ).isoformat()
        else:
            row["potential_train_test_date_start"] = ""
            row["potential_train_test_date_end"] = ""

    version_stats: dict[str, dict[str, Any]] = {}
    timing_counts = Counter()
    for prediction in predictions:
        raw_version = prediction.get("model_version")
        version_key = "" if raw_version is None else str(raw_version)
        stats = version_stats.setdefault(
            version_key,
            {
                "prediction_rows": 0,
                "prediction_dates": set(),
                "raw_values": set(),
                "rows_before_version": 0,
                "rows_on_version": 0,
                "rows_after_version": 0,
                "rows_unverifiable": 0,
            },
        )
        stats["prediction_rows"] += 1
        pred_date = prediction.get("trade_date")
        if pred_date is not None:
            stats["prediction_dates"].add(pred_date)
        stats["raw_values"].add(raw_version)
        parsed_version_date = _parse_model_version(raw_version)
        if raw_version is None or str(raw_version).strip() == "":
            stats["rows_unverifiable"] += 1
            timing_counts["missing_version"] += 1
        elif pred_date is None:
            stats["rows_unverifiable"] += 1
            timing_counts["missing_prediction_date"] += 1
        elif parsed_version_date is None:
            stats["rows_unverifiable"] += 1
            timing_counts["unverifiable_version_date"] += 1
        elif pred_date < parsed_version_date:
            stats["rows_before_version"] += 1
            timing_counts["prediction_before_model_version"] += 1
        elif pred_date == parsed_version_date:
            stats["rows_on_version"] += 1
            timing_counts["prediction_on_model_version"] += 1
        else:
            stats["rows_after_version"] += 1
            timing_counts["prediction_after_model_version"] += 1

    model_rows: list[dict[str, Any]] = []
    matched_any_versions: list[str] = []
    for version_key in sorted(version_stats):
        stats = version_stats[version_key]
        raw_values = sorted(
            {"" if value is None else str(value) for value in stats["raw_values"]}
        )
        parsed_date = _parse_model_version(version_key) if version_key else None
        matched_sample_dates: list[date] = []
        if parsed_date is not None:
            for sample_date in sorted(per_date):
                start = sample_date + timedelta(days=1)
                end = sample_date + timedelta(days=train_window_days)
                if start <= parsed_date <= end:
                    matched_sample_dates.append(sample_date)

        if version_key == "":
            status = "missing_model_version"
            reason = "model_predictions row has no model_version"
        elif parsed_date is None:
            status = "unverifiable_model_version"
            reason = "model_version is not date-like; cannot place in rolling training window"
        elif matched_sample_dates:
            status = "potentially_affected"
            reason = "model_version date falls inside one or more affected sample training windows"
            matched_any_versions.append(version_key)
        else:
            status = "outside_training_windows"
            reason = "model_version date does not fall in any affected sample training window"

        prediction_dates = sorted(stats["prediction_dates"])
        model_rows.append(
            {
                "model_version": version_key if version_key else "(missing)",
                "raw_version_values": ";".join(raw_values),
                "evidence_status": status,
                "reason": reason,
                "prediction_rows": stats["prediction_rows"],
                "prediction_rows_before_model_version": stats["rows_before_version"],
                "prediction_rows_on_model_version": stats["rows_on_version"],
                "prediction_rows_after_model_version": stats["rows_after_version"],
                "prediction_rows_unverifiable_timing": stats["rows_unverifiable"],
                "prediction_dates": ";".join(day.isoformat() for day in prediction_dates),
                "matched_affected_sample_dates": ";".join(
                    day.isoformat() for day in matched_sample_dates
                ),
                "parsed_version_date": parsed_date.isoformat() if parsed_date else "",
            }
        )

    affected_prediction_rows = sum(
        row["prediction_rows"]
        for row in model_rows
        if row["evidence_status"] == "potentially_affected"
    )
    summary = {
        "train_window_days": train_window_days,
        "affected_candidate_rows": len(affected_rows),
        "affected_sample_dates": [day.isoformat() for day in sorted(per_date)],
        "affected_prediction_rows_under_observed_versions": affected_prediction_rows,
        "potential_affected_model_versions": sorted(matched_any_versions),
        "observed_model_versions": [
            row["model_version"] for row in model_rows
        ],
        "prediction_rows_total": len(predictions),
        "prediction_rows_before_model_version": timing_counts.get(
            "prediction_before_model_version", 0
        ),
        "prediction_timing_breakdown": dict(sorted(timing_counts.items())),
        "training_windows": windows,
        "evidence_boundary": (
            "Potential impact only: training membership is inferred from the current rolling "
            "formula (sample date in [test_date-TRAIN_WINDOW_DAYS, test_date-1]) and model_versions "
            "observed in model_predictions. Model artifacts were not read, historical execution "
            "membership/label timing cannot be proven, and no model was retrained."
        ),
    }
    return summary, model_rows


def run_audit(
    sqlite_path: str | Path,
    duckdb_path: str | Path,
    output_dir: str | Path,
    *,
    train_window_days: Optional[int] = None,
) -> dict[str, Any]:
    sqlite_path = Path(sqlite_path)
    duckdb_path = Path(duckdb_path)
    output_dir = Path(output_dir)
    if train_window_days is None:
        try:
            train_window_days = int(
                os.getenv("TRAIN_WINDOW_DAYS", str(DEFAULT_TRAIN_WINDOW_DAYS))
            )
        except ValueError:
            train_window_days = DEFAULT_TRAIN_WINDOW_DAYS
    if train_window_days < 1:
        raise ValueError("train_window_days must be positive")

    if output_dir.exists() and output_dir.is_file():
        raise ValueError(f"Output path is a file: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="label_audit_sqlite_") as temp_name:
        sqlite_data, sqlite_before, sqlite_after, _ = _read_sqlite_snapshot(
            sqlite_path, Path(temp_name)
        )
    duckdb_data, duckdb_before, duckdb_after = _read_duckdb_snapshot(duckdb_path)

    identity_payload = json.dumps(
        {
            "rules_version": RULES_VERSION,
            "sqlite": sqlite_before,
            "duckdb": duckdb_before,
            "train_window_days": train_window_days,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    audit_version = "la-" + hashlib.sha256(identity_payload.encode("utf-8")).hexdigest()[:16]

    calendar = _build_calendar(duckdb_data["session_rows"])
    coverage_by_date, pools_by_date, invalid_pool_dates = _normalize_duckdb_data(duckdb_data)
    limit_up_by_date: dict[date, set[str]] = sqlite_data["limit_up_by_date"]
    sentiment_dates: set[date] = sqlite_data["sentiment_dates"]

    old_rule_cache: dict[date, tuple[Optional[date], Optional[str], str]] = {}

    def old_rule(day: date) -> tuple[Optional[date], Optional[str], str]:
        if day not in old_rule_cache:
            old_rule_cache[day] = _old_rule_for_date(
                day, limit_up_by_date, sentiment_dates
            )
        return old_rule_cache[day]

    target_cache: dict[date, dict[str, Any]] = {}

    def target_info(target_date: Optional[date]) -> dict[str, Any]:
        if target_date is None:
            return _resolve_target(None, coverage_by_date, pools_by_date)
        if target_date not in target_cache:
            target_cache[target_date] = _resolve_target(
                target_date, coverage_by_date, pools_by_date, invalid_pool_dates
            )
        return target_cache[target_date]

    candidate_rows: list[dict[str, Any]] = []
    features = sorted(
        sqlite_data["features"],
        key=lambda row: (
            row["trade_date"] or date.min,
            row["stock_code"],
            str(row.get("row_order", "")),
        ),
    )

    for feature in features:
        sample_date = feature["trade_date"]
        code = feature["stock_code"]
        old_label = feature["old_label"]
        if old_label is not None:
            try:
                old_label = int(old_label)
            except (TypeError, ValueError):
                old_label = None

        target_date: Optional[date] = None
        calendar_reason: Optional[str] = None
        if not calendar["ok"]:
            calendar_reason = f"calendar_invalid:{calendar['reason']}"
        elif sample_date is None:
            calendar_reason = "invalid_sample_date"
        elif sample_date not in calendar["by_date"]:
            calendar_reason = "sample_date_not_in_calendar"
        elif sample_date not in calendar["next_by_date"]:
            calendar_reason = "no_next_session"
        else:
            target_date = calendar["next_by_date"][sample_date]

        if calendar_reason:
            target = {
                "target_date": target_date,
                "status": calendar_reason,
                "complete": False,
                "codes": set(),
                "records": None,
                "pools_count": None,
                "reason": calendar_reason,
            }
        else:
            target = target_info(target_date)

        candidate_label = _pool_member_label(code, target)
        if candidate_label is None:
            candidate_status = "unknown"
        elif target["status"] == "complete_empty":
            candidate_status = "labeled_negative_complete_empty"
        elif candidate_label == 1:
            candidate_status = "labeled_positive"
        else:
            candidate_status = "labeled_negative"

        if sample_date is not None:
            old_rule_date, old_rule_source, old_rule_basis = old_rule(sample_date)
        else:
            old_rule_date, old_rule_source, old_rule_basis = None, None, "invalid_sample_date"
        old_rule_label, old_rule_label_basis = _old_rule_label(
            code, old_rule_date, old_rule_source, limit_up_by_date
        )
        same_source_label, same_source_basis = _same_source_target_label(
            code, target["target_date"], limit_up_by_date
        )
        old_label_matches_rule = (
            None
            if old_label is None or old_rule_label is None
            else old_label == old_rule_label
        )

        # Same-source (DuckDB/HiThink) comparison on the old inferred date vs the
        # true next session, plus old-label vs DuckDB old-date source comparison.
        if old_rule_date is None:
            duckdb_old_info = {
                "target_date": None,
                "status": "no_old_rule_date",
                "complete": False,
                "codes": set(),
                "records": None,
                "pools_count": None,
                "reason": "old rule found no date",
            }
        else:
            duckdb_old_info = target_info(old_rule_date)
        duckdb_old_date_label = _pool_member_label(code, duckdb_old_info)
        duckdb_old_date_basis = (
            f"duckdb.limit-up@{old_rule_date.isoformat()}:{duckdb_old_info['status']}"
            if old_rule_date is not None
            else "duckdb.limit-up:no_old_rule_date"
        )

        diff_status = _difference_status(old_label, candidate_label)
        if (
            sample_date is not None
            and old_rule_date is not None
            and target["target_date"] is not None
        ):
            date_changed: Optional[bool] = old_rule_date != target["target_date"]
        else:
            date_changed = None
        date_effect = _tristate_diff(duckdb_old_date_label, candidate_label)
        source_effect = _tristate_diff(old_label, duckdb_old_date_label)
        sqlite_target_effect = _tristate_diff(same_source_label, candidate_label)
        sqlite_old_target_effect = _tristate_diff(old_label, same_source_label)
        old_vs_same = _compare_state(old_label, same_source_label)
        same_vs_candidate = _compare_state(same_source_label, candidate_label)
        old_vs_candidate = _compare_state(old_label, candidate_label)
        old_vs_duckdb_old = _compare_state(old_label, duckdb_old_date_label)
        duckdb_old_vs_candidate = _compare_state(duckdb_old_date_label, candidate_label)

        attribution_flags: list[str] = []
        if diff_status == "match":
            attribution_flags.append("no_difference")
        if old_label is None:
            attribution_flags.append("old_label_missing")
        if candidate_label is None:
            attribution_flags.append("candidate_unknown")
        if old_rule_date is None:
            attribution_flags.append("old_rule_date_missing")
        elif date_changed is None:
            attribution_flags.append("old_rule_date_comparison_unknown")
        elif date_changed and old_label is not None:
            attribution_flags.append("old_rule_date_shift")
        if date_effect is True:
            attribution_flags.append("date_effect")
        elif date_effect is None:
            attribution_flags.append("date_effect_unknown")
        if source_effect is True:
            attribution_flags.append("source_effect")
        elif source_effect is None and old_label is not None:
            attribution_flags.append("source_effect_unknown")
        if sqlite_target_effect is True:
            attribution_flags.append("sqlite_target_effect")
        if (
            target["target_date"] is not None
            and same_source_label is None
        ):
            attribution_flags.append("same_source_target_missing")

        basis_parts = [
            f"rules={RULES_VERSION}",
            "calendar=duckdb.sessions",
            "label_source=duckdb.limit-up(pools+coverage)"
            if target["complete"]
            else f"label_source=duckdb.limit-up(pools+coverage):{target['status']}",
            f"old_rule={old_rule_basis}",
            f"same_source={same_source_basis}",
            f"duckdb_old_date={duckdb_old_date_basis}",
        ]
        if target["complete"]:
            basis_parts.append(
                f"target={target['status']}(records={target['records']},pools={target['pools_count']})"
            )

        candidate_rows.append(
            {
                "audit_version": audit_version,
                "rules_version": RULES_VERSION,
                "trade_date": _iso(sample_date),
                "stock_code": code,
                "stock_name": feature.get("stock_name", ""),
                "old_label": old_label,
                "old_label_present": old_label is not None,
                "old_label_status": (
                    "unlabeled"
                    if old_label is None
                    else ("positive" if old_label == 1 else "negative")
                ),
                "candidate_label": candidate_label,
                "candidate_label_status": candidate_status,
                "basis": "; ".join(basis_parts),
                "target_session_date": target["target_date"],
                "target_session_n": (
                    calendar["by_date"].get(target["target_date"])
                    if calendar["ok"] and target["target_date"] is not None
                    else None
                ),
                "coverage_status": target["status"],
                "coverage_reason": target["reason"],
                "coverage_records": target["records"],
                "pool_member_count": target["pools_count"],
                "old_rule_date": old_rule_date,
                "old_rule_source": old_rule_source or "",
                "old_rule_basis": old_rule_basis,
                "old_rule_label": old_rule_label,
                "old_rule_label_basis": old_rule_label_basis,
                "old_label_matches_old_rule": old_label_matches_rule,
                "same_source_target_label": same_source_label,
                "same_source_basis": same_source_basis,
                "duckdb_old_date_label": duckdb_old_date_label,
                "duckdb_old_date_coverage_status": duckdb_old_info["status"],
                "duckdb_old_date_basis": duckdb_old_date_basis,
                "difference_status": diff_status,
                "old_vs_same_source": old_vs_same,
                "same_source_vs_candidate": same_vs_candidate,
                "old_vs_candidate": old_vs_candidate,
                "old_label_vs_duckdb_old_date": old_vs_duckdb_old,
                "duckdb_old_date_vs_candidate": duckdb_old_vs_candidate,
                "date_changed": date_changed,
                "date_effect": date_effect,
                "source_effect": source_effect,
                "sqlite_target_effect": sqlite_target_effect,
                "sqlite_old_target_effect": sqlite_old_target_effect,
                "attribution": "|".join(attribution_flags),
                "affected_by_candidate": old_label != candidate_label,
                "_sample_date": sample_date,
            }
        )

    training_summary, model_rows = _summarize_training_impact(
        candidate_rows, sqlite_data["predictions"], train_window_days
    )

    # ---- tracking audit ----
    tracking_rows: list[dict[str, Any]] = []
    for track in sorted(
        sqlite_data["tracks"],
        key=lambda row: (
            row["rec_date"] or date.min,
            row["track_date"] or date.min,
            row["stock_code"],
        ),
    ):
        rec_date = track["rec_date"]
        track_date = track["track_date"]
        code = track["stock_code"]
        expected: Optional[date] = None
        calendar_reason: Optional[str] = None
        if not calendar["ok"]:
            calendar_reason = f"calendar_invalid:{calendar['reason']}"
        elif rec_date is None:
            calendar_reason = "invalid_rec_date"
        elif rec_date not in calendar["by_date"]:
            calendar_reason = "rec_date_not_in_calendar"
        elif rec_date not in calendar["next_by_date"]:
            calendar_reason = "no_next_session"
        else:
            expected = calendar["next_by_date"][rec_date]

        if calendar_reason:
            target = {
                "target_date": expected,
                "status": calendar_reason,
                "complete": False,
                "codes": set(),
                "records": None,
                "pools_count": None,
                "reason": calendar_reason,
            }
        else:
            target = target_info(expected)

        if calendar_reason:
            track_date_status = "unknown"
        elif expected is None:
            track_date_status = "no_next_session"
        elif track_date == expected:
            track_date_status = "date_match"
        else:
            track_date_status = "date_mismatch"

        candidate_pool_hit: Optional[int]
        if target["complete"]:
            candidate_pool_hit = 1 if code in target["codes"] else 0
        else:
            candidate_pool_hit = None

        if rec_date is not None:
            old_rule_date, old_rule_source, _ = old_rule(rec_date)
        else:
            old_rule_date, old_rule_source = None, None
        matches_old_rule_date = (
            (track_date == old_rule_date)
            if track_date is not None and old_rule_date is not None
            else None
        )

        if track_date_status == "date_mismatch":
            impact = "confirmed_wrong_track_date"
        elif track_date_status == "date_match":
            impact = "track_date_matches_calendar"
        else:
            impact = "unknown"

        tracking_rows.append(
            {
                "audit_version": audit_version,
                "rules_version": RULES_VERSION,
                "rec_date": rec_date,
                "track_date": track_date,
                "stock_code": code,
                "stock_name": track.get("stock_name", ""),
                "old_is_hit": track.get("is_hit"),
                "old_max_return": track.get("max_return"),
                "old_close_return": track.get("close_return"),
                "old_rec_rank": track.get("rec_rank"),
                "expected_next_session_date": expected,
                "track_date_status": track_date_status,
                "calendar_reason": calendar_reason or "",
                "old_rule_date": old_rule_date,
                "old_rule_source": old_rule_source or "",
                "track_date_matches_old_rule_date": matches_old_rule_date,
                "target_coverage_status": target["status"],
                "target_coverage_reason": target["reason"],
                "candidate_pool_hit": candidate_pool_hit,
                "impact": impact,
                "evidence_note": (
                    "pool membership on the true next session only; price-based hit/return was not recomputed"
                ),
            }
        )

    # ---- coverage target details ----
    coverage_targets: list[dict[str, Any]] = []
    target_dates = sorted(target_cache)
    for day in target_dates:
        info = target_cache[day]
        coverage_targets.append(
            {
                "target_session_date": day.isoformat(),
                "status": info["status"],
                "complete": info["complete"],
                "coverage_records": info["records"],
                "pools_count": info["pools_count"],
                "reason": info["reason"],
            }
        )

    diff_counts = Counter(row["difference_status"] for row in candidate_rows)
    coverage_counts = Counter(row["coverage_status"] for row in candidate_rows)
    track_status_counts = Counter(row["track_date_status"] for row in tracking_rows)
    attribution_counts = Counter()
    for row in candidate_rows:
        for flag in row["attribution"].split("|"):
            if flag:
                attribution_counts[flag] += 1
    old_rule_source_counts = Counter(
        row["old_rule_source"] or "(none)" for row in candidate_rows
    )
    old_labeled_rows = [row for row in candidate_rows if row["old_label"] is not None]
    unlabeled_rows = [row for row in candidate_rows if row["old_label"] is None]
    comparison_breakdown = {
        "old_labeled_rows": len(old_labeled_rows),
        "old_labeled_date_changed_rows": sum(
            1 for row in old_labeled_rows if row["date_changed"] is True
        ),
        "old_labeled_date_changed_label_changed": sum(
            1
            for row in old_labeled_rows
            if row["date_changed"] is True
            and row["candidate_label"] is not None
            and row["old_label"] != row["candidate_label"]
        ),
        "old_labeled_same_date_label_changed": sum(
            1
            for row in old_labeled_rows
            if row["date_changed"] is False
            and row["candidate_label"] is not None
            and row["old_label"] != row["candidate_label"]
        ),
        "old_labeled_same_date_source_changed": sum(
            1
            for row in old_labeled_rows
            if row["date_changed"] is False and row["source_effect"] is True
        ),
        "old_labeled_date_effect_true": sum(
            1 for row in old_labeled_rows if row["date_effect"] is True
        ),
        "old_labeled_date_effect_unknown": sum(
            1 for row in old_labeled_rows if row["date_effect"] is None
        ),
        "old_labeled_source_effect_true": sum(
            1 for row in old_labeled_rows if row["source_effect"] is True
        ),
        "old_labeled_source_effect_unknown": sum(
            1 for row in old_labeled_rows if row["source_effect"] is None
        ),
        "old_unlabeled_rows": len(unlabeled_rows),
        "old_unlabeled_candidate_known": sum(
            1 for row in unlabeled_rows if row["candidate_label"] is not None
        ),
        "old_unlabeled_candidate_unknown": sum(
            1 for row in unlabeled_rows if row["candidate_label"] is None
        ),
    }

    summary = {
        "audit_version": audit_version,
        "rules_version": RULES_VERSION,
        "artifact_dir_name": audit_version,
        "inputs": {
            "sqlite_sha256": sqlite_before,
            "duckdb_sha256": duckdb_before,
            "sqlite_after_sha256": sqlite_after,
            "duckdb_after_sha256": duckdb_after,
            "sqlite_unchanged": sqlite_before == sqlite_after,
            "duckdb_unchanged": duckdb_before == duckdb_after,
            "sqlite_table_presence": sqlite_data["table_presence"],
            "duckdb_table_presence": duckdb_data["table_presence"],
            "sqlite_missing_tables": sqlite_data["missing_tables"],
        },
        "calendar": {
            "ok": calendar["ok"],
            "reason": calendar["reason"],
            "session_count": calendar["count"],
            "min_date": _iso(calendar.get("min_date")),
            "max_date": _iso(calendar.get("max_date")),
        },
        "counts": {
            "stock_feature_rows": len(candidate_rows),
            "old_labeled": sum(1 for row in candidate_rows if row["old_label"] is not None),
            "old_unlabeled": sum(1 for row in candidate_rows if row["old_label"] is None),
            "candidate_labeled": sum(
                1 for row in candidate_rows if row["candidate_label"] is not None
            ),
            "candidate_unknown": sum(
                1 for row in candidate_rows if row["candidate_label"] is None
            ),
            "candidate_positive": sum(
                1 for row in candidate_rows if row["candidate_label"] == 1
            ),
            "candidate_negative": sum(
                1 for row in candidate_rows if row["candidate_label"] == 0
            ),
            "difference_status": dict(sorted(diff_counts.items())),
            "match": diff_counts.get("match", 0),
            "mismatch": diff_counts.get("mismatch", 0),
            "previously_unlabeled": diff_counts.get("previously_unlabeled", 0),
            "candidate_unknown_rows": diff_counts.get("candidate_unknown", 0),
            "both_unlabeled_unknown": diff_counts.get("both_unlabeled_unknown", 0),
            "affected_by_candidate": sum(
                1 for row in candidate_rows if row["affected_by_candidate"]
            ),
            "coverage_status": dict(sorted(coverage_counts.items())),
            "attribution_flags": dict(sorted(attribution_counts.items())),
            "old_rule_source": dict(sorted(old_rule_source_counts.items())),
            "comparison_breakdown": comparison_breakdown,
            "track_rows": len(tracking_rows),
            "track_date_status": dict(sorted(track_status_counts.items())),
            "track_date_mismatch": track_status_counts.get("date_mismatch", 0),
            "track_affected_by_date": sum(
                1 for row in tracking_rows if row["impact"] == "confirmed_wrong_track_date"
            ),
        },
        "coverage_targets": coverage_targets,
        "training_impact": training_summary,
        "models": {
            "model_predictions_table_present": sqlite_data["table_presence"].get(
                "model_predictions", False
            ),
            "observed_model_versions": training_summary["observed_model_versions"],
            "potential_affected_model_versions": training_summary[
                "potential_affected_model_versions"
            ],
            "model_rows": model_rows,
            "evidence_boundary": training_summary["evidence_boundary"],
        },
        "tracking": {
            "affected_rows": track_status_counts.get("date_mismatch", 0),
            "status_counts": dict(sorted(track_status_counts.items())),
            "evidence_boundary": (
                "Only stored rec_date/track_date are compared to the full session calendar; "
                "price-based is_hit/returns are not recomputed and no track_results row is updated."
            ),
        },
        "recommendations": {
            "table_present": sqlite_data["table_presence"].get("recommendations", False),
            "row_count_not_modified": sqlite_data["recommendation_count"],
        },
        "evidence_boundaries": EVIDENCE_BOUNDARIES,
        "notes": [
            "Unknown coverage/candidate labels and unknown effect comparisons are null in candidates.csv, never false and never 0.",
            "date_effect compares DuckDB/HiThink complete-pool labels between the old inferred date and the true next session; source_effect compares old_label with the DuckDB/HiThink complete-pool label on the old inferred date.",
            "same_source_target_label uses SQLite daily_limit_up on the true next session; if SQLite has no rows there it is unknown, not negative.",
        ],
    }

    # ---- deterministic artifact generation ----
    candidate_fields = [
        "audit_version",
        "rules_version",
        "trade_date",
        "stock_code",
        "stock_name",
        "old_label",
        "old_label_present",
        "old_label_status",
        "candidate_label",
        "candidate_label_status",
        "basis",
        "target_session_date",
        "target_session_n",
        "coverage_status",
        "coverage_reason",
        "coverage_records",
        "pool_member_count",
        "old_rule_date",
        "old_rule_source",
        "old_rule_basis",
        "old_rule_label",
        "old_rule_label_basis",
        "old_label_matches_old_rule",
        "same_source_target_label",
        "same_source_basis",
        "duckdb_old_date_label",
        "duckdb_old_date_coverage_status",
        "duckdb_old_date_basis",
        "difference_status",
        "old_vs_same_source",
        "same_source_vs_candidate",
        "old_vs_candidate",
        "old_label_vs_duckdb_old_date",
        "duckdb_old_date_vs_candidate",
        "date_changed",
        "date_effect",
        "source_effect",
        "sqlite_target_effect",
        "sqlite_old_target_effect",
        "attribution",
        "potential_train_test_date_start",
        "potential_train_test_date_end",
        "affected_by_candidate",
    ]
    candidate_csv_rows = []
    for row in candidate_rows:
        out_row = dict(row)
        for date_field in (
            "target_session_date",
            "old_rule_date",
        ):
            out_row[date_field] = _iso(row.get(date_field))
        candidate_csv_rows.append(out_row)

    difference_csv_rows = [
        row for row in candidate_csv_rows if row["difference_status"] != "match"
    ]

    tracking_fields = [
        "audit_version",
        "rules_version",
        "rec_date",
        "track_date",
        "stock_code",
        "stock_name",
        "old_is_hit",
        "old_max_return",
        "old_close_return",
        "old_rec_rank",
        "expected_next_session_date",
        "track_date_status",
        "calendar_reason",
        "old_rule_date",
        "old_rule_source",
        "track_date_matches_old_rule_date",
        "target_coverage_status",
        "target_coverage_reason",
        "candidate_pool_hit",
        "impact",
        "evidence_note",
    ]
    tracking_csv_rows = []
    for row in tracking_rows:
        out_row = dict(row)
        out_row["rec_date"] = _iso(row.get("rec_date"))
        out_row["track_date"] = _iso(row.get("track_date"))
        out_row["expected_next_session_date"] = _iso(
            row.get("expected_next_session_date")
        )
        out_row["old_rule_date"] = _iso(row.get("old_rule_date"))
        tracking_csv_rows.append(out_row)

    model_fields = [
        "model_version",
        "raw_version_values",
        "evidence_status",
        "reason",
        "prediction_rows",
        "prediction_rows_before_model_version",
        "prediction_rows_on_model_version",
        "prediction_rows_after_model_version",
        "prediction_rows_unverifiable_timing",
        "prediction_dates",
        "matched_affected_sample_dates",
        "parsed_version_date",
    ]

    artifacts = {
        "summary.json": json.dumps(
            summary, ensure_ascii=False, indent=2, sort_keys=True
        )
        + "\n",
        "candidates.csv": _csv_text(candidate_csv_rows, candidate_fields),
        "differences.csv": _csv_text(difference_csv_rows, candidate_fields),
        "tracking.csv": _csv_text(tracking_csv_rows, tracking_fields),
        "models.csv": _csv_text(model_rows, model_fields),
    }

    # Never overwrite an existing batch. Same input -> identical deterministic batch;
    # changed input -> different audit_version directory.
    version_dir = output_dir / audit_version
    if version_dir.exists():
        if not version_dir.is_dir():
            raise RuntimeError(f"Existing output path is not a directory: {version_dir}")
        existing_names = sorted(path.name for path in version_dir.iterdir())
        if existing_names != sorted(artifacts):
            raise RuntimeError(
                f"Existing batch {audit_version} has unexpected contents; refusing to overwrite"
            )
        for name, content in artifacts.items():
            if (version_dir / name).read_bytes() != content.encode("utf-8"):
                raise RuntimeError(
                    f"Existing batch {audit_version}/{name} differs; refusing to overwrite"
                )
        reused = True
    else:
        temp_output = Path(
            tempfile.mkdtemp(prefix=f".{audit_version}.tmp-", dir=str(output_dir))
        )
        try:
            for name, content in artifacts.items():
                (temp_output / name).write_bytes(content.encode("utf-8"))
            os.rename(temp_output, version_dir)
        except Exception:
            shutil.rmtree(temp_output, ignore_errors=True)
            raise
        reused = False

    return {
        "audit_version": audit_version,
        "rules_version": RULES_VERSION,
        "output_dir": str(version_dir),
        "reused_existing_batch": reused,
        "artifact_names": sorted(artifacts),
        "summary": summary,
        "candidate_count": len(candidate_rows),
        "difference_count": len(difference_csv_rows),
        "tracking_count": len(tracking_rows),
        "model_row_count": len(model_rows),
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only StockAdvisor label/tracking audit. Reads explicit SQLite and "
            "DuckDB snapshots and writes a versioned candidate batch to an independent output directory."
        )
    )
    parser.add_argument("--sqlite", required=True, type=Path, help="SQLite snapshot path (read-only)")
    parser.add_argument("--duckdb", required=True, type=Path, help="DuckDB market history path (read-only)")
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="Independent output directory; existing batches are never overwritten",
    )
    parser.add_argument(
        "--train-window-days",
        type=int,
        default=None,
        help="Override rolling training window days (default env TRAIN_WINDOW_DAYS or 180)",
    )
    args = parser.parse_args(argv)
    try:
        result = run_audit(
            args.sqlite,
            args.duckdb,
            args.output,
            train_window_days=args.train_window_days,
        )
    except Exception as error:  # noqa: BLE001 - CLI reports clear failure
        print(f"label_audit failed: {error}", file=sys.stderr)
        return 1
    summary = result["summary"]
    counts = summary["counts"]
    print(
        json.dumps(
            {
                "audit_version": result["audit_version"],
                "rules_version": result["rules_version"],
                "output_dir": result["output_dir"],
                "reused_existing_batch": result["reused_existing_batch"],
                "stock_feature_rows": counts["stock_feature_rows"],
                "match": counts["match"],
                "mismatch": counts["mismatch"],
                "previously_unlabeled": counts["previously_unlabeled"],
                "candidate_unknown": counts["candidate_unknown"],
                "track_date_mismatch": counts["track_date_mismatch"],
                "artifacts": result["artifact_names"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
