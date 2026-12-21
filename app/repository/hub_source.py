"""Read-only access to Go Data Hub published tables for Python ``--from-hub`` runs.

This module only opens the SQLite database in ``?mode=ro`` mode, reads the
projected ``hub_*`` tables, and maps them into the legacy AKShare column schema
consumed by :class:`app.repository.limit_up_repo.LimitUpRepository`.  It never
writes ``hub_*`` tables and never imports external network adapters.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date as Date
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import pandas as pd


class HubDataUnavailableError(RuntimeError):
    """Raised when the hub has no complete published data for a trade date."""


LIMIT_UP_COLUMNS = [
    "代码",
    "名称",
    "最新价",
    "涨跌幅",
    "成交额",
    "流通市值",
    "换手率",
    "连板数",
    "首次封板时间",
    "最后封板时间",
    "封板资金",
    "炸板次数",
    "所属行业",
    "涨停统计",
]


def _connect_readonly(db_path: str) -> sqlite3.Connection:
    path = Path(db_path)
    if not path.exists():
        raise HubDataUnavailableError(f"hub database not found: {db_path}")
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
        con.row_factory = sqlite3.Row
        return con
    except sqlite3.Error as exc:
        raise HubDataUnavailableError(f"cannot open hub database read-only: {exc}") from exc


def _table_names(con: sqlite3.Connection) -> set:
    return {
        row[0]
        for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }


def _table_columns(con: sqlite3.Connection, table: str) -> set:
    try:
        return {row[1] for row in con.execute(f"PRAGMA table_info({table})").fetchall()}
    except sqlite3.Error:
        return set()


def _as_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _lookup(row: Mapping[str, Any], *names: str) -> Any:
    keys = row.keys()
    for name in names:
        if name in keys:
            return row[name]
    return None


def _normalize_code(value: Any) -> str:
    text = str(value or "").strip()
    if text.isdigit() and len(text) < 6:
        text = text.zfill(6)
    return text


def _stat_text(stat_days: Any, stat_boards: Any) -> Optional[str]:
    days = _as_int(stat_days)
    boards = _as_int(stat_boards)
    if days is None and boards is None:
        return None
    return f"{days or 0}天{boards or 0}板"


def _pool_item_to_row(row: Mapping[str, Any]) -> Optional[dict]:
    code = _normalize_code(_lookup(row, "stock_code", "code"))
    if not code:
        return None
    board_height = _lookup(row, "board_height")
    return {
        "代码": code,
        "名称": _lookup(row, "stock_name", "name") or "",
        "最新价": _lookup(row, "price"),
        "涨跌幅": _lookup(row, "pct_change"),
        "成交额": _lookup(row, "amount_yuan"),
        "流通市值": _lookup(row, "float_market_cap"),
        "换手率": _lookup(row, "turnover_rate"),
        "连板数": board_height,
        "首次封板时间": _lookup(row, "first_board_time"),
        "最后封板时间": _lookup(row, "last_board_time"),
        "封板资金": _lookup(row, "seal_amount_yuan"),
        "炸板次数": _lookup(row, "open_count"),
        "所属行业": _lookup(row, "industry"),
        "涨停统计": _stat_text(
            _lookup(row, "stat_days"), _lookup(row, "stat_boards")
        ),
    }


def _payload_codes(payload: Mapping[str, Any]) -> Optional[List[str]]:
    codes = payload.get("codes")
    if codes is None:
        return None
    if not isinstance(codes, list):
        raise HubDataUnavailableError("limit_up snapshot payload.codes is not a list")
    normalized: List[str] = []
    for item in codes:
        if not isinstance(item, (str, int)):
            raise HubDataUnavailableError("limit_up snapshot contains invalid code")
        code = _normalize_code(item)
        if not re.fullmatch(r"\d{6}", code):
            raise HubDataUnavailableError(f"limit_up snapshot contains invalid code {item!r}")
        normalized.append(code)
    return normalized


def _inspect_limit_up_snapshot(
    con: sqlite3.Connection,
    tables: set,
    trade_date: str,
    snapshot_id: Optional[str],
) -> Tuple[Optional[dict], Optional[str]]:
    """Validate published limit_up snapshots and optional requested snapshot id.

    Returns ``(complete_snapshot, effective_snapshot_id)`` where
    ``complete_snapshot`` is a dict with ``snapshot_id``, ``payload`` and
    ``codes`` when a complete current snapshot exists.  Raises when a known
    snapshot is non-complete, invalid, stale, or does not match ``snapshot_id``.
    """
    has_snapshots = "hub_snapshots" in tables
    has_current = "hub_current" in tables

    if snapshot_id:
        if not has_snapshots:
            raise HubDataUnavailableError(
                f"snapshot_id {snapshot_id!r} cannot be verified: hub_snapshots table missing"
            )
        matches = con.execute(
            "SELECT dataset, quality FROM hub_snapshots WHERE trade_date = ? AND snapshot_id = ?",
            (trade_date, snapshot_id),
        ).fetchall()
        if not matches:
            raise HubDataUnavailableError(
                f"snapshot_id {snapshot_id!r} does not match published snapshots for {trade_date}"
            )
        complete_datasets = [
            str(row["dataset"])
            for row in matches
            if str(row["quality"] or "").strip().lower() == "complete"
        ]
        if not complete_datasets:
            raise HubDataUnavailableError(
                f"snapshot_id {snapshot_id!r} is not complete for {trade_date}"
            )
        if has_current:
            for row in matches:
                dataset = str(row["dataset"])
                current = con.execute(
                    "SELECT snapshot_id FROM hub_current WHERE dataset = ? AND trade_date = ?",
                    (dataset, trade_date),
                ).fetchone()
                if current is not None and current[0] != snapshot_id:
                    raise HubDataUnavailableError(
                        f"snapshot_id {snapshot_id!r} is not current for dataset {dataset} on {trade_date}"
                    )

    complete_snapshot: Optional[dict] = None
    if has_current and has_snapshots:
        current = con.execute(
            """
            SELECT s.snapshot_id, s.quality, s.payload_json, s.available_at
            FROM hub_current c
            JOIN hub_snapshots s
              ON s.dataset = c.dataset
             AND s.trade_date = c.trade_date
             AND s.snapshot_id = c.snapshot_id
            WHERE c.dataset = 'limit_up' AND c.trade_date = ?
            """,
            (trade_date,),
        ).fetchone()
        if current is not None:
            quality = str(current["quality"] or "").strip().lower()
            if quality != "complete":
                raise HubDataUnavailableError(
                    f"limit_up snapshot {current['snapshot_id']} for {trade_date} has quality {quality or 'missing'}"
                )
            raw_payload = current["payload_json"]
            try:
                payload = (
                    json.loads(raw_payload)
                    if isinstance(raw_payload, (str, bytes))
                    else raw_payload
                )
            except (TypeError, ValueError) as exc:
                raise HubDataUnavailableError(
                    f"limit_up snapshot {current['snapshot_id']} has invalid payload: {exc}"
                ) from exc
            if not isinstance(payload, dict):
                raise HubDataUnavailableError(
                    f"limit_up snapshot {current['snapshot_id']} payload is not an object"
                )
            if payload.get("is_final") is False:
                raise HubDataUnavailableError(
                    f"limit_up snapshot {current['snapshot_id']} is not final"
                )
            codes = _payload_codes(payload)
            complete_snapshot = {
                "snapshot_id": current["snapshot_id"],
                "payload": payload,
                "codes": codes,
            }
        else:
            has_history = con.execute(
                "SELECT 1 FROM hub_snapshots WHERE dataset = 'limit_up' AND trade_date = ? LIMIT 1",
                (trade_date,),
            ).fetchone()
            if has_history is not None:
                raise HubDataUnavailableError(
                    f"limit_up snapshot for {trade_date} exists but is not current"
                )
    elif has_snapshots:
        has_history = con.execute(
            "SELECT 1 FROM hub_snapshots WHERE dataset = 'limit_up' AND trade_date = ? LIMIT 1",
            (trade_date,),
        ).fetchone()
        if has_history is not None:
            raise HubDataUnavailableError(
                f"limit_up snapshot for {trade_date} exists but has no current pointer"
            )
    elif has_current:
        dangling = con.execute(
            "SELECT 1 FROM hub_current WHERE dataset = 'limit_up' AND trade_date = ? LIMIT 1",
            (trade_date,),
        ).fetchone()
        if dangling is not None:
            raise HubDataUnavailableError(
                f"limit_up current pointer for {trade_date} has no snapshot record"
            )

    effective_id = snapshot_id
    if complete_snapshot is not None:
        effective_id = complete_snapshot.get("snapshot_id") or snapshot_id
    return complete_snapshot, effective_id


def _load_limit_up_rows(
    con: sqlite3.Connection,
    tables: set,
    trade_date: str,
    complete_snapshot: Optional[dict],
) -> Tuple[List[dict], Dict[str, int]]:
    rows: List[dict] = []
    pool_counts = {"limit_up": 0, "broken": 0, "limit_down": 0}
    if "hub_limit_pools" in tables:
        raw_rows = con.execute(
            """
            SELECT * FROM hub_limit_pools
            WHERE trade_date = ? AND pool_type = 'limit_up'
            ORDER BY stock_code
            """,
            (trade_date,),
        ).fetchall()
        for raw in raw_rows:
            mapped = _pool_item_to_row(raw)
            if mapped is not None:
                rows.append(mapped)
        for raw in con.execute(
            """
            SELECT pool_type, COUNT(*) AS cnt FROM hub_limit_pools
            WHERE trade_date = ? AND pool_type IN ('limit_up', 'broken', 'limit_down')
            GROUP BY pool_type
            """,
            (trade_date,),
        ).fetchall():
            pool_type = str(raw["pool_type"])
            if pool_type in pool_counts:
                pool_counts[pool_type] = int(raw["cnt"] or 0)

    if not rows and complete_snapshot is not None:
        payload = complete_snapshot.get("payload") or {}
        items = payload.get("items")
        if isinstance(items, list) and items:
            for item in items:
                if isinstance(item, Mapping):
                    mapped = _pool_item_to_row(item)
                    if mapped is not None:
                        rows.append(mapped)
        elif complete_snapshot.get("codes"):
            # Complete snapshot whose projection rows are absent: preserve the
            # authoritative code list instead of inventing an empty pool.
            for code in complete_snapshot["codes"]:
                rows.append(
                    {
                        "代码": code,
                        "名称": "",
                        "最新价": None,
                        "涨跌幅": None,
                        "成交额": None,
                        "流通市值": None,
                        "换手率": None,
                        "连板数": None,
                        "首次封板时间": None,
                        "最后封板时间": None,
                        "封板资金": None,
                        "炸板次数": None,
                        "所属行业": None,
                        "涨停统计": None,
                    }
                )
    if rows:
        pool_counts["limit_up"] = max(pool_counts["limit_up"], len(rows))
    return rows, pool_counts


def _load_sentiment_row(
    con: sqlite3.Connection,
    tables: set,
    trade_date: str,
) -> Optional[dict]:
    if "hub_sentiment_daily" in tables:
        row = con.execute(
            "SELECT * FROM hub_sentiment_daily WHERE trade_date = ? LIMIT 1",
            (trade_date,),
        ).fetchone()
        if row is not None:
            return dict(row)
    if "hub_indicator_sentiment_daily" in tables:
        columns = _table_columns(con, "hub_indicator_sentiment_daily")
        order_clauses = []
        if "formula_version" in columns:
            order_clauses.append(
                "CASE WHEN formula_version = 'market.sentiment.v2' THEN 0 ELSE 1 END"
            )
        if "st_scope" in columns:
            order_clauses.append(
                "CASE WHEN st_scope = 'include_st' THEN 0 ELSE 1 END"
            )
        sql = "SELECT * FROM hub_indicator_sentiment_daily WHERE trade_date = ?"
        if order_clauses:
            sql += " ORDER BY " + ", ".join(order_clauses)
        sql += " LIMIT 1"
        row = con.execute(sql, (trade_date,)).fetchone()
        if row is not None:
            return dict(row)
    return None


def _build_sentiment(
    row: Optional[dict],
    rows: List[dict],
    pool_counts: Dict[str, int],
    trade_date: str,
) -> dict:
    row = row or {}
    limit_up_count = _as_int(row.get("limit_up_count"))
    if limit_up_count is None:
        limit_up_count = len(rows) if (rows or row) else 0
    broken_count = _as_int(row.get("broken_count"))
    if broken_count is None:
        broken_count = _as_int(row.get("blinked_count"))
    if broken_count is None and "broken" in pool_counts:
        broken_count = pool_counts["broken"]
    limit_down_count = _as_int(row.get("limit_down_count"))
    if limit_down_count is None and "limit_down" in pool_counts:
        limit_down_count = pool_counts["limit_down"]

    max_height = _as_int(row.get("max_board_height"))
    if max_height is None and rows:
        heights = [
            h
            for h in (_as_int(r.get("连板数")) for r in rows)
            if h is not None
        ]
        if heights:
            max_height = max(heights)

    sentiment = {
        "trade_date": trade_date,
        "up_count": _as_int(row.get("up_count")),
        "down_count": _as_int(row.get("down_count")),
        "limit_up_count": limit_up_count,
        "limit_down_count": limit_down_count,
        "blinked_count": broken_count,
        "broken_count": broken_count,
        "max_board_height": max_height,
        "blink_rate": _as_float(row.get("blink_rate")),
        "prev_zt_avg_pct": _as_float(row.get("prev_zt_avg_pct")),
        "total_amount_yi": _as_float(row.get("total_amount_yi")),
        "sentiment_score": _as_float(row.get("sentiment_score")),
    }
    for optional_key in ("formula_version", "sentiment_st_scope", "sentiment_stage", "quality"):
        if optional_key in row:
            sentiment[optional_key] = row.get(optional_key)
    if "sentiment_st_scope" not in sentiment and "st_scope" in row:
        sentiment["sentiment_st_scope"] = row.get("st_scope")
    if "quality" not in sentiment and "sentiment_quality" in row:
        sentiment["quality"] = row.get("sentiment_quality")
    return sentiment


def load_hub_day_data(
    db_path: str,
    trade_date: Date,
    snapshot_id: Optional[str] = None,
) -> dict:
    """Load one day's published hub limit-up pool and sentiment data read-only."""
    trade_date_str = trade_date.isoformat() if hasattr(trade_date, "isoformat") else str(trade_date)
    con = _connect_readonly(db_path)
    try:
        try:
            tables = _table_names(con)
            complete_snapshot, effective_id = _inspect_limit_up_snapshot(
                con, tables, trade_date_str, snapshot_id
            )
            pool_rows, pool_counts = _load_limit_up_rows(
                con, tables, trade_date_str, complete_snapshot
            )
            sentiment_row = _load_sentiment_row(con, tables, trade_date_str)
        except sqlite3.Error as exc:
            raise HubDataUnavailableError(
                f"failed reading hub data for {trade_date_str}: {exc}"
            ) from exc
    finally:
        con.close()

    if complete_snapshot is None and sentiment_row is None and not pool_rows:
        raise HubDataUnavailableError(
            f"no complete published hub data for {trade_date_str}"
        )

    df = pd.DataFrame(pool_rows, columns=LIMIT_UP_COLUMNS)
    sentiment = _build_sentiment(sentiment_row, pool_rows, pool_counts, trade_date_str)
    return {
        "trade_date": trade_date_str,
        "limit_up_df": df,
        "df": df,
        "sentiment": sentiment,
        "pool_counts": pool_counts,
        "limit_up_count": len(pool_rows),
        "snapshot_id": effective_id,
    }
