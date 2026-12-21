"""Label source selection for training (XUE-24 / XUE-17).

The default source derives labels from the database's published limit-up
observation (complete ``hub_current`` snapshot first, exact-next-day legacy
rows only as compatibility evidence) using the exchange calendar.  Setting
``STOCK_LABEL_BATCH`` explicitly selects an audited candidate batch directory
(``candidates.csv`` + ``summary.json``); any validation failure raises instead
of silently falling back to the old source.
"""

from __future__ import annotations

import csv
import json
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from app.models.orm import StockFeatures
from app.repository.limit_up_repo import LimitUpRepository
from app.utils.market_calendar import is_session, next_session, timestamp_session_date

RULES_VERSION = "xue-24.label-audit.v1"
_REQUIRED_COLUMNS = {
    "audit_version",
    "rules_version",
    "trade_date",
    "stock_code",
    "candidate_label",
    "candidate_label_status",
    "target_session_date",
    "coverage_status",
}
_CODE_RE = re.compile(r"^\d{6}$")


def _as_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _require_date(value: Any, field: str) -> date:
    parsed = _as_date(value)
    if parsed is None:
        raise ValueError(f"Invalid {field} date: {value!r}")
    return parsed


def _normalize_code(value: Any) -> str:
    text = str(value or "").strip()
    if text.isdigit() and len(text) < 6:
        text = text.zfill(6)
    return text


def _parse_optional_int(value: Any) -> Optional[int]:
    text = str(value if value is not None else "").strip()
    if text == "":
        return None
    if text in ("0", "1"):
        return int(text)
    raise ValueError(f"Invalid candidate label value: {value!r}")


_batch_cache: Dict[Tuple[Any, ...], Dict[Tuple[date, str], Tuple[int, date]]] = {}


def _load_candidate_batch(batch_dir: Path) -> Dict[Tuple[date, str], Tuple[int, date]]:
    if not batch_dir.exists() or not batch_dir.is_dir():
        raise ValueError(f"STOCK_LABEL_BATCH is not a directory: {batch_dir}")
    summary_path = batch_dir / "summary.json"
    candidates_path = batch_dir / "candidates.csv"
    if not summary_path.is_file():
        raise ValueError(f"STOCK_LABEL_BATCH missing summary.json: {summary_path}")
    if not candidates_path.is_file():
        raise ValueError(f"STOCK_LABEL_BATCH missing candidates.csv: {candidates_path}")
    try:
        summary_stat = summary_path.stat()
        candidates_stat = candidates_path.stat()
        cache_key = (
            str(batch_dir.resolve()),
            summary_stat.st_mtime_ns,
            summary_stat.st_size,
            candidates_stat.st_mtime_ns,
            candidates_stat.st_size,
        )
        cached = _batch_cache.get(cache_key)
        if cached is not None:
            return cached
    except OSError as exc:
        raise ValueError(f"Cannot stat candidate batch files in {batch_dir}: {exc}") from exc

    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Invalid summary.json in {batch_dir}: {exc}") from exc
    if not isinstance(summary, dict):
        raise ValueError("summary.json must be a JSON object")

    audit_version = str(summary.get("audit_version") or "").strip()
    rules_version = str(summary.get("rules_version") or "").strip()
    if not audit_version:
        raise ValueError("summary.json missing audit_version")
    if not re.fullmatch(r"la-[0-9a-f]{16}", audit_version):
        raise ValueError(f"Invalid candidate batch audit_version format: {audit_version!r}")
    if batch_dir.name != audit_version:
        raise ValueError(
            f"Candidate directory name {batch_dir.name!r} does not match "
            f"summary audit_version {audit_version!r}"
        )
    if rules_version != RULES_VERSION:
        raise ValueError(
            f"Unsupported candidate batch rules_version: {rules_version!r} "
            f"(expected {RULES_VERSION!r})"
        )
    if summary.get("artifact_dir_name") not in (None, "", audit_version):
        raise ValueError("summary.json artifact_dir_name does not match audit_version")
    calendar_info = summary.get("calendar")
    if isinstance(calendar_info, dict) and calendar_info.get("ok") is False:
        raise ValueError("Candidate batch summary reports invalid calendar")
    inputs = summary.get("inputs")
    if isinstance(inputs, dict):
        for flag in ("sqlite_unchanged", "duckdb_unchanged"):
            if flag in inputs and inputs[flag] is False:
                raise ValueError(f"Candidate batch input was modified: {flag}")

    rows: Dict[Tuple[date, str], Tuple[int, date]] = {}
    seen = set()
    total = 0
    labeled = 0
    unknown = 0
    positive = 0
    negative = 0
    try:
        with candidates_path.open("r", encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames is None:
                raise ValueError("candidates.csv is empty")
            missing = _REQUIRED_COLUMNS - set(reader.fieldnames)
            if missing:
                raise ValueError(
                    "candidates.csv missing required columns: " + ", ".join(sorted(missing))
                )
            for row in reader:
                total += 1
                if str(row.get("audit_version") or "").strip() != audit_version:
                    raise ValueError("candidates.csv audit_version does not match summary.json")
                if str(row.get("rules_version") or "").strip() != rules_version:
                    raise ValueError("candidates.csv rules_version does not match summary.json")

                sample_date = _require_date(row.get("trade_date"), "trade_date")
                code = _normalize_code(row.get("stock_code"))
                if not _CODE_RE.fullmatch(code):
                    raise ValueError(f"Invalid six-digit stock_code: {row.get('stock_code')!r}")
                supported = is_session(sample_date)
                expected_target = next_session(sample_date) if supported else None
                raw_target = str(row.get("target_session_date") or "").strip()
                target_date = _require_date(raw_target, "target_session_date") if raw_target else None
                if supported and expected_target is not None and target_date is not None:
                    if target_date != expected_target:
                        raise ValueError(
                            f"Candidate target date {target_date} is not next session of "
                            f"{sample_date} ({expected_target})"
                        )

                label = _parse_optional_int(row.get("candidate_label"))
                status = str(row.get("candidate_label_status") or "").strip()
                coverage = str(row.get("coverage_status") or "").strip()
                if label is None:
                    if status != "unknown":
                        raise ValueError(
                            f"Unknown candidate label has status {status!r}"
                        )
                    if coverage in ("complete_empty", "complete_nonempty"):
                        raise ValueError(
                            "Unknown candidate label conflicts with complete coverage"
                        )
                    unknown += 1
                else:
                    if status == "unknown":
                        raise ValueError("Labeled candidate row has status 'unknown'")
                    if label == 1:
                        if status != "labeled_positive":
                            raise ValueError(f"Positive label has inconsistent status {status!r}")
                        if coverage == "complete_empty":
                            raise ValueError("Positive label conflicts with complete_empty pool")
                        positive += 1
                    else:
                        if status not in ("labeled_negative", "labeled_negative_complete_empty"):
                            raise ValueError(f"Negative label has inconsistent status {status!r}")
                        negative += 1
                    if coverage not in ("complete_empty", "complete_nonempty"):
                        raise ValueError(
                            f"Labeled candidate row has non-complete coverage {coverage!r}"
                        )
                    if status == "labeled_negative_complete_empty" and coverage != "complete_empty":
                        raise ValueError("complete_empty status does not match coverage")
                    if supported and expected_target is not None and target_date is None:
                        raise ValueError("Labeled candidate row missing valid target_session_date")
                    labeled += 1

                key = (sample_date, code)
                if key in seen:
                    raise ValueError(f"Duplicate candidate row: {sample_date} {code}")
                seen.add(key)
                if label is not None and supported and expected_target is not None:
                    rows[key] = (label, target_date)
    except (OSError, csv.Error) as exc:
        raise ValueError(f"Failed to read candidates.csv in {batch_dir}: {exc}") from exc

    counts = summary.get("counts")
    if isinstance(counts, dict):
        expected_counts = {
            "stock_feature_rows": total,
            "candidate_labeled": labeled,
            "candidate_unknown": unknown,
            "candidate_positive": positive,
            "candidate_negative": negative,
        }
        for key, observed in expected_counts.items():
            if key in counts:
                try:
                    expected = int(counts[key])
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"Invalid summary count {key}: {counts[key]!r}") from exc
                if expected != observed:
                    raise ValueError(
                        f"summary.json count {key}={expected} does not match "
                        f"candidates.csv ({observed})"
                    )
    _batch_cache[cache_key] = rows
    if len(_batch_cache) > 8:
        for old_key in list(_batch_cache)[:-4]:
            _batch_cache.pop(old_key, None)
    return rows


def _observation_visible(observation, as_of: date) -> bool:
    if observation.trade_date > as_of:
        return False
    if observation.available_at:
        available_day = timestamp_session_date(observation.available_at)
        if available_day is None or available_day > as_of:
            return False
    return True


def _resolve_old_source(
    session: Session,
    start_date: date,
    end_date: date,
    as_of: date,
) -> Dict[Tuple[date, str], int]:
    rows = (
        session.query(StockFeatures.trade_date, StockFeatures.stock_code)
        .filter(
            StockFeatures.trade_date >= start_date,
            StockFeatures.trade_date <= end_date,
        )
        .all()
    )
    by_date: Dict[date, set] = {}
    for sample_date, code in rows:
        normalized = _normalize_code(code)
        if not _CODE_RE.fullmatch(normalized):
            continue
        by_date.setdefault(sample_date, set()).add(normalized)

    limit_up_repo = LimitUpRepository(session)
    labels: Dict[Tuple[date, str], int] = {}
    for sample_date in sorted(by_date):
        if not is_session(sample_date):
            continue
        target_date = next_session(sample_date)
        if target_date is None or target_date > as_of:
            continue
        observation = limit_up_repo.get_limit_up_observation(target_date)
        if not observation.complete or not _observation_visible(observation, as_of):
            continue
        codes = observation.codes or frozenset()
        for code in by_date[sample_date]:
            labels[(sample_date, code)] = 1 if code in codes else 0
    return labels


def resolve_labels(
    session: Session,
    start_date: date,
    end_date: date,
    as_of: date,
) -> Dict[Tuple[date, str], int]:
    """Resolve available T+1 labels for feature rows in ``[start_date, end_date]``.

    Returns ``{(sample_date, six_digit_code): 0|1}`` containing only labels
    that are known/available by the post-market ``as_of`` date and whose exact
    next trading session is supported by the calendar.  When
    ``STOCK_LABEL_BATCH`` is set, the audited candidate batch is the sole
    source and any validation error raises; when unset, the database's old
    source is used with exact-next-session evidence only.
    """
    start = _as_date(start_date)
    end = _as_date(end_date)
    cutoff = _as_date(as_of)
    if start is None or end is None or cutoff is None:
        raise ValueError(f"Invalid date range/as_of: {start_date!r}, {end_date!r}, {as_of!r}")
    if start > end:
        raise ValueError("start_date must not be later than end_date")

    raw_batch = os.environ.get("STOCK_LABEL_BATCH")
    if raw_batch is not None:
        raw_batch = raw_batch.strip()
        if not raw_batch:
            raise ValueError("STOCK_LABEL_BATCH is set but empty")
        batch_rows = _load_candidate_batch(Path(raw_batch))
        result: Dict[Tuple[date, str], int] = {}
        for (sample_date, code), (label, target_date) in batch_rows.items():
            if sample_date < start or sample_date > end:
                continue
            if target_date > cutoff:
                continue
            result[(sample_date, code)] = label
        return result

    return _resolve_old_source(session, start, end, cutoff)
