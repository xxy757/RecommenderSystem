"""Pure cross-language mirror of market.sentiment.v1 and market.sentiment.v2.

This module intentionally imports only the Python standard library. It never
reads files, databases, network resources or system clocks.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

VERSION_SENTIMENT_V1 = "market.sentiment.v1"
VERSION_SENTIMENT_V2 = "market.sentiment.v2"
DEFAULT_SENTIMENT_VERSION = VERSION_SENTIMENT_V2
ST_SCOPE_INCLUDE = "include_st"
ST_SCOPE_EXCLUDE = "exclude_st"


@dataclass
class SentimentInputs:
    up_count: int = 0
    down_count: int = 0
    flat_count: int = 0
    breadth_known: bool = False
    limit_up_count: int = 0
    limit_down_count: int = 0
    broken_count: int = 0
    limit_up_known: bool = False
    limit_down_known: bool = False
    broken_known: bool = False
    prev_zt_avg_pct: Optional[float] = None
    prev_zt_known: bool = False
    prev_zt_count: int = 0
    st_scope: str = ST_SCOPE_INCLUDE
    snapshot_id: str = ""
    trade_date: str = ""
    time_label: str = ""


@dataclass
class SentimentComponents:
    breadth_score: Optional[float] = None
    limit_strength_score: Optional[float] = None
    seal_success_score: Optional[float] = None
    prev_zt_premium_score: Optional[float] = None

    def to_dict(self) -> dict[str, Optional[float]]:
        return {
            "breadth_score": self.breadth_score,
            "limit_strength_score": self.limit_strength_score,
            "seal_success_score": self.seal_success_score,
            "prev_zt_premium_score": self.prev_zt_premium_score,
        }


def _get(obj: Any, *names: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj:
                return obj[name]
        return default
    for name in names:
        if hasattr(obj, name):
            return getattr(obj, name)
    for name in names:
        camel = "".join(part.capitalize() if i else part for i, part in enumerate(name.split("_")))
        if hasattr(obj, camel):
            return getattr(obj, camel)
    return default


def _round_away(value: float, digits: int) -> float:
    factor = 10 ** digits
    scaled = value * factor
    if scaled >= 0:
        return math.floor(scaled + 0.5) / factor
    return math.ceil(scaled - 0.5) / factor


def _round2(value: float) -> float:
    return _round_away(value, 2)


def _round4(value: float) -> float:
    return _round_away(value, 4)


def _clamp_score(value: float) -> float:
    return max(0.0, min(100.0, value))


def _normalize_scope(scope: Any) -> str:
    text = str(scope or "").strip()
    if text == ST_SCOPE_EXCLUDE:
        return ST_SCOPE_EXCLUDE
    return ST_SCOPE_INCLUDE


def is_st_stock(name: str) -> bool:
    """Return whether a stock name belongs to the ST risk-warning family."""
    upper = str(name or "").strip().upper()
    return upper.startswith(("ST", "*ST", "SST", "S*ST"))


def classify_stage(score: Optional[float]) -> tuple[str, str]:
    """Map a composite sentiment score to its fixed stage and Chinese label."""
    if score is None:
        return "unavailable", "暂无数据"
    if score < 30:
        return "freezing", "冰点"
    if score < 50:
        return "repair", "修复"
    if score < 70:
        return "ferment", "发酵"
    return "climax", "高潮"


def _coerce_inputs(inputs: Any) -> dict[str, Any]:
    if isinstance(inputs, SentimentInputs):
        raw = {key: getattr(inputs, key) for key in inputs.__dataclass_fields__}
    elif isinstance(inputs, Mapping):
        raw = dict(inputs)
    else:
        raw = {}
    def pick(*names: str, default: Any = None) -> Any:
        for name in names:
            if name in raw:
                return raw[name]
        return _get(inputs, *names, default=default)
    prev_raw = pick("prev_zt_avg_pct", "prev_zt_average_pct", "prevZTAvgPct")
    return {
        "up_count": int(pick("up_count", default=0) or 0),
        "down_count": int(pick("down_count", default=0) or 0),
        "flat_count": int(pick("flat_count", default=0) or 0),
        "breadth_known": bool(pick("breadth_known", default=False)),
        "limit_up_count": int(pick("limit_up_count", default=0) or 0),
        "limit_down_count": int(pick("limit_down_count", default=0) or 0),
        "broken_count": int(pick("broken_count", default=0) or 0),
        "limit_up_known": bool(pick("limit_up_known", default=False)),
        "limit_down_known": bool(pick("limit_down_known", default=False)),
        "broken_known": bool(pick("broken_known", default=False)),
        "prev_zt_avg_pct": None if prev_raw is None else float(prev_raw),
        "prev_zt_known": bool(pick("prev_zt_known", default=False)),
        "prev_zt_count": int(pick("prev_zt_count", default=0) or 0),
        "st_scope": _normalize_scope(pick("st_scope", "sentiment_st_scope", default=ST_SCOPE_INCLUDE)),
        "snapshot_id": str(pick("snapshot_id", default="") or ""),
        "trade_date": str(pick("trade_date", default="") or ""),
        "time_label": str(pick("time_label", default="") or ""),
    }


def compute_sentiment(inputs: Any, version: str = DEFAULT_SENTIMENT_VERSION) -> dict[str, Any]:
    """Evaluate one versioned sentiment formula over explicit value inputs."""
    if not version:
        version = DEFAULT_SENTIMENT_VERSION
    data = _coerce_inputs(inputs)
    if version == VERSION_SENTIMENT_V1:
        return _compute_v1(data, version)
    return _compute_v2(data, version)


def _compute_v1(data: dict[str, Any], version: str) -> dict[str, Any]:
    breadth = 50.0
    if data["breadth_known"] and data["up_count"] + data["down_count"] > 0:
        breadth = data["up_count"] / (data["up_count"] + data["down_count"]) * 100.0
    limit = 50.0
    if data["limit_up_known"] and data["limit_down_known"] and data["limit_up_count"] + data["limit_down_count"] > 0:
        limit = data["limit_up_count"] / (data["limit_up_count"] + data["limit_down_count"]) * 100.0
    blink_rate = 0.0
    if data["limit_up_known"] and data["broken_known"] and data["limit_up_count"] + data["broken_count"] > 0:
        blink_rate = _round4(data["broken_count"] / (data["limit_up_count"] + data["broken_count"]))
    seal = (1.0 - blink_rate) * 100.0
    prev_avg = data["prev_zt_avg_pct"] if data["prev_zt_known"] and data["prev_zt_avg_pct"] is not None else 0.0
    prev = _clamp_score(50.0 + prev_avg * 8.0)
    composite = 0.35 * breadth + 0.25 * limit + 0.20 * seal + 0.20 * prev
    score = _round2(_clamp_score(composite))
    stage, label = classify_stage(score)
    return {
        "formula_version": VERSION_SENTIMENT_V1,
        "sentiment_score": score,
        "sentiment_stage": stage,
        "sentiment_stage_label": label,
        "sentiment_quality": "complete",
        "sentiment_st_scope": data["st_scope"],
        "snapshot_id": data["snapshot_id"],
        "blink_rate": blink_rate,
        "prev_zt_avg_pct": prev_avg,
        "sentiment_components": {
            "breadth_score": breadth,
            "limit_strength_score": limit,
            "seal_success_score": seal,
            "prev_zt_premium_score": prev,
        },
        "sentiment_missing_reasons": [],
    }


def _compute_v2(data: dict[str, Any], version: str) -> dict[str, Any]:
    reasons: list[str] = []
    breadth: Optional[float] = None
    limit: Optional[float] = None
    seal: Optional[float] = None
    prev: Optional[float] = None
    blink_rate: Optional[float] = None
    prev_avg: Optional[float] = None

    if not data["breadth_known"]:
        reasons.append("breadth_missing")
    elif data["up_count"] + data["down_count"] <= 0:
        reasons.append("breadth_zero_denominator")
    else:
        breadth = data["up_count"] / (data["up_count"] + data["down_count"]) * 100.0

    if not data["limit_up_known"] or not data["limit_down_known"]:
        reasons.append("limit_pool_missing")
    elif data["limit_up_count"] + data["limit_down_count"] <= 0:
        reasons.append("limit_pool_zero_denominator")
    else:
        limit = data["limit_up_count"] / (data["limit_up_count"] + data["limit_down_count"]) * 100.0

    if not data["limit_up_known"] or not data["broken_known"]:
        reasons.append("seal_pool_missing")
    elif data["limit_up_count"] + data["broken_count"] <= 0:
        reasons.append("seal_pool_zero_denominator")
    else:
        blink_rate = _round4(data["broken_count"] / (data["limit_up_count"] + data["broken_count"]))
        seal = (1.0 - blink_rate) * 100.0

    if not data["prev_zt_known"] or data["prev_zt_avg_pct"] is None:
        reasons.append("prev_zt_missing")
    else:
        prev_avg = _round2(data["prev_zt_avg_pct"])
        prev = _clamp_score(50.0 + 8.0 * prev_avg)

    valid = sum(value is not None for value in (breadth, limit, seal, prev))
    quality = "complete" if valid == 4 else ("partial" if valid > 0 else "missing")
    score: Optional[float] = None
    if valid == 4:
        composite = 0.35 * breadth + 0.25 * limit + 0.20 * seal + 0.20 * prev  # type: ignore[operator]
        score = _round2(_clamp_score(composite))
    stage, label = classify_stage(score)
    return {
        "formula_version": VERSION_SENTIMENT_V2,
        "sentiment_score": score,
        "sentiment_stage": stage,
        "sentiment_stage_label": label,
        "sentiment_quality": quality,
        "sentiment_st_scope": data["st_scope"],
        "snapshot_id": data["snapshot_id"],
        "blink_rate": blink_rate,
        "prev_zt_avg_pct": prev_avg,
        "sentiment_components": {
            "breadth_score": breadth,
            "limit_strength_score": limit,
            "seal_success_score": seal,
            "prev_zt_premium_score": prev,
        },
        "sentiment_missing_reasons": [] if valid == 4 else reasons,
    }


# ---------------------------------------------------------------------------
# Pure value-rule helpers and overview builder (mirrors Go model/indicators)
# ---------------------------------------------------------------------------

def limit_threshold_pct(code: str, name: str) -> float:
    upper = str(name or "").strip().upper()
    if upper.startswith(("ST", "*ST", "SST", "S*ST")):
        return 4.8
    c = str(code or "").strip()
    if c.startswith(("300", "301", "688", "689")):
        return 19.6
    if c.startswith(("8", "4")) or c.startswith("92"):
        return 29.4
    return 9.8


def _f(obj: Any, name: str, default: float = 0.0) -> float:
    value = _get(obj, name, default=default)
    if value is None:
        return default
    return float(value)


def _s(obj: Any, name: str, default: str = "") -> str:
    value = _get(obj, name, default=default)
    if value is None:
        return default
    return str(value)


def is_at_limit_up(quote: Any) -> bool:
    price = _f(quote, "price")
    if price <= 0:
        return False
    limit_up = _f(quote, "limit_up_price")
    if limit_up > 0:
        return price >= limit_up - 0.005
    return _f(quote, "pct_change") >= limit_threshold_pct(_s(quote, "code"), _s(quote, "name"))


def is_at_limit_down(quote: Any) -> bool:
    price = _f(quote, "price")
    if price <= 0:
        return False
    limit_down = _f(quote, "limit_down_price")
    if limit_down > 0:
        return price <= limit_down + 0.005
    return _f(quote, "pct_change") <= -limit_threshold_pct(_s(quote, "code"), _s(quote, "name"))


def touched_limit_up_but_broken(quote: Any) -> bool:
    price = _f(quote, "price")
    high = _f(quote, "high")
    pre_close = _f(quote, "pre_close")
    if price <= 0 or high <= 0 or pre_close <= 0:
        return False
    if is_at_limit_up(quote):
        return False
    limit_up = _f(quote, "limit_up_price")
    if limit_up > 0:
        return high >= limit_up - 0.005
    high_pct = (high - pre_close) / pre_close * 100.0
    return high_pct >= limit_threshold_pct(_s(quote, "code"), _s(quote, "name"))


def _float_or_none(value: Any) -> Optional[float]:
    if value is None:
        return None
    return float(value)


def build_overview(
    overview_inputs: Any,
    version: str = DEFAULT_SENTIMENT_VERSION,
    st_scope: Optional[str] = None,
) -> dict[str, Any]:
    """Pure overview builder mirroring Go indicators.BuildOverview."""
    if not version:
        version = DEFAULT_SENTIMENT_VERSION
    scope = _normalize_scope(
        st_scope if st_scope is not None else _get(overview_inputs, "st_scope", default=ST_SCOPE_INCLUDE)
    )
    trade_date = _s(overview_inputs, "trade_date")
    phase = _s(overview_inputs, "phase")
    updated_at = _get(overview_inputs, "updated_at", default=None)
    snapshot_id = _s(overview_inputs, "snapshot_id")
    raw_quotes = list(_get(overview_inputs, "quotes", default=[]) or [])
    raw_pools = _get(overview_inputs, "pools", default={}) or {}
    raw_known = _get(overview_inputs, "pool_known", default={}) or {}

    names: dict[str, str] = {}
    for q in raw_quotes:
        code = _s(q, "code")
        if code:
            names[code] = _s(q, "name")
    for items in raw_pools.values():
        for item in items or []:
            code = _s(item, "code")
            if code and not names.get(code):
                names[code] = _s(item, "name")

    def allowed(code: str, fallback_name: str = "") -> bool:
        if scope != ST_SCOPE_EXCLUDE:
            return True
        name = fallback_name or names.get(code, "")
        return not is_st_stock(name)

    distribution = [
        {"label": label, "count": 0}
        for label in ["跌停", "<-7%", "-7~-5%", "-5~-3%", "-3~0%", "平", "0~3%", "3~5%", "5~7%", ">7%", "涨停"]
    ]
    quote_map: dict[str, Any] = {}
    for q in raw_quotes:
        quote_map[_s(q, "code")] = q

    up = down = flat = 0
    total_amount = 0.0
    quote_valid = 0
    lu_quotes: set[str] = set()
    ld_quotes: set[str] = set()
    br_quotes: set[str] = set()
    for code, q in quote_map.items():
        if not allowed(code, _s(q, "name")) or _f(q, "price") <= 0:
            continue
        quote_valid += 1
        total_amount += _f(q, "amount_yuan")
        lu = is_at_limit_up(q)
        ld = is_at_limit_down(q)
        if lu:
            lu_quotes.add(code)
        if ld:
            ld_quotes.add(code)
        if touched_limit_up_but_broken(q):
            br_quotes.add(code)
        pct = _f(q, "pct_change")
        if pct > 0.001:
            up += 1
        elif pct < -0.001:
            down += 1
        else:
            flat += 1
        if ld:
            distribution[0]["count"] += 1
        elif pct < -7:
            distribution[1]["count"] += 1
        elif pct < -5:
            distribution[2]["count"] += 1
        elif pct < -3:
            distribution[3]["count"] += 1
        elif pct < -0.001:
            distribution[4]["count"] += 1
        elif pct <= 0.001:
            distribution[5]["count"] += 1
        elif lu:
            distribution[10]["count"] += 1
        elif pct <= 3:
            distribution[6]["count"] += 1
        elif pct <= 5:
            distribution[7]["count"] += 1
        elif pct <= 7:
            distribution[8]["count"] += 1
        else:
            distribution[9]["count"] += 1

    def filtered_pool(pool_type: str) -> list[Any]:
        items = raw_pools.get(pool_type) or []
        out: list[Any] = []
        seen: set[str] = set()
        for item in items:
            code = _s(item, "code")
            if code in seen or not allowed(code, _s(item, "name")):
                continue
            seen.add(code)
            out.append(item)
        return out

    lu_items = filtered_pool("limit_up")
    br_items = filtered_pool("broken")
    ld_items = filtered_pool("limit_down")
    prev_items = filtered_pool("prev_limit_up")

    def pool_known(pool_type: str) -> bool:
        if bool(raw_known.get(pool_type)):
            return True
        return len(raw_pools.get(pool_type) or []) > 0

    lu_pool_known = pool_known("limit_up")
    ld_pool_known = pool_known("limit_down")
    br_pool_known = pool_known("broken")

    lu_set = {_s(it, "code") for it in lu_items} if lu_pool_known else set(lu_quotes)
    ld_set = {_s(it, "code") for it in ld_items} if ld_pool_known else set(ld_quotes)
    br_set = {_s(it, "code") for it in br_items} if br_pool_known else set(br_quotes)
    for code in br_set:
        lu_set.discard(code)

    max_board = 0
    if lu_pool_known:
        for it in lu_items:
            if _s(it, "code") in lu_set:
                max_board = max(max_board, int(_get(it, "board_height", default=0) or 0))

    prev_avg = 0.0
    prev_ptr: Optional[float] = None
    prev_count = len(prev_items)
    if prev_count > 0:
        prev_avg = _round2(sum(_f(it, "pct_change") for it in prev_items) / prev_count)
        prev_ptr = prev_avg

    lu_count = len(lu_set)
    ld_count = len(ld_set)
    br_count = len(br_set)
    blink_rate = 0.0
    if lu_count + br_count > 0:
        blink_rate = _round4(br_count / (lu_count + br_count))

    sentiment_inputs = {
        "up_count": up,
        "down_count": down,
        "flat_count": flat,
        "breadth_known": quote_valid > 0,
        "limit_up_count": lu_count,
        "limit_down_count": ld_count,
        "broken_count": br_count,
        "limit_up_known": lu_pool_known or quote_valid > 0,
        "limit_down_known": ld_pool_known or quote_valid > 0,
        "broken_known": br_pool_known or quote_valid > 0,
        "prev_zt_avg_pct": prev_ptr,
        "prev_zt_known": prev_count > 0,
        "prev_zt_count": prev_count,
        "st_scope": scope,
        "snapshot_id": snapshot_id,
        "trade_date": trade_date,
    }
    result = compute_sentiment(sentiment_inputs, version)
    indices = list(_get(overview_inputs, "indices", default=[]) or [])
    overview = {
        "trade_date": trade_date,
        "phase": phase,
        "updated_at": updated_at,
        "indices": indices,
        "total_stocks": up + down + flat,
        "up_count": up,
        "down_count": down,
        "flat_count": flat,
        "limit_up_count": lu_count,
        "limit_down_count": ld_count,
        "broken_count": br_count,
        "blink_rate": blink_rate,
        "max_board_height": max_board,
        "prev_zt_avg_pct": prev_avg,
        "total_amount_yi": _round2(total_amount / 1e8),
        "sentiment_score": result["sentiment_score"],
        "formula_version": result["formula_version"],
        "sentiment_stage": result["sentiment_stage"],
        "sentiment_stage_label": result["sentiment_stage_label"],
        "sentiment_quality": result["sentiment_quality"],
        "sentiment_st_scope": result["sentiment_st_scope"],
        "sentiment_components": result["sentiment_components"],
        "sentiment_missing_reasons": result["sentiment_missing_reasons"],
        "snapshot_id": result["snapshot_id"],
        "distribution": distribution,
    }
    quote_quality = _get(overview_inputs, "quote_quality", default=None)
    if quote_quality is not None:
        overview["quote_quality"] = quote_quality
    pool_quality = _get(overview_inputs, "pool_quality", default=None)
    if pool_quality:
        overview["pool_quality"] = pool_quality
    return overview


def _infer_counts_input(day: Any, default_scope: str) -> dict[str, Any]:
    data: dict[str, Any] = {}
    trade_date = _get(day, "trade_date", default=_get(day, "date", default=""))
    data["trade_date"] = str(trade_date or "")
    data["snapshot_id"] = str(_get(day, "snapshot_id", default="") or "")
    data["time_label"] = str(_get(day, "time_label", default="") or "")
    data["st_scope"] = _normalize_scope(_get(day, "st_scope", default=default_scope))
    for name in ("up_count", "down_count", "flat_count", "limit_up_count", "limit_down_count", "broken_count", "prev_zt_count"):
        data[name] = int(_get(day, name, default=0) or 0)
    prev_raw = _get(day, "prev_zt_avg_pct", default=None)
    data["prev_zt_avg_pct"] = None if prev_raw is None else float(prev_raw)
    for flag, inferred in (
        ("breadth_known", ("up_count", "down_count")),
        ("limit_up_known", ("limit_up_count",)),
        ("limit_down_known", ("limit_down_count",)),
        ("broken_known", ("broken_count",)),
    ):
        explicit = _get(day, flag, default=None)
        if explicit is not None:
            data[flag] = bool(explicit)
        else:
            data[flag] = any(_get(day, name, default=None) is not None for name in inferred)
    explicit_prev = _get(day, "prev_zt_known", default=None)
    if explicit_prev is not None:
        data["prev_zt_known"] = bool(explicit_prev)
    else:
        data["prev_zt_known"] = data["prev_zt_avg_pct"] is not None
    return data


def backfill_daily_sentiment(
    daily_inputs: Iterable[Any],
    version: str = DEFAULT_SENTIMENT_VERSION,
    st_scope: str = ST_SCOPE_INCLUDE,
) -> dict[str, Any]:
    """Recompute historical daily sentiment with explicit calculability disclosure.

    Missing intraday curves are never fabricated; only complete daily inputs can
    produce a score and the result reports total/calculable/partial/missing days.
    """
    rows: list[dict[str, Any]] = []
    for day in daily_inputs or []:
        raw_overview = _get(day, "overview_inputs", default=None)
        if isinstance(raw_overview, Mapping) or hasattr(raw_overview, "quotes"):
            base = dict(raw_overview) if isinstance(raw_overview, Mapping) else raw_overview
            ov = build_overview(base, version=version, st_scope=st_scope)
            trade_date = _get(day, "trade_date", default=ov.get("trade_date", ""))
            row = {
                "trade_date": str(trade_date or ov.get("trade_date", "")),
                "formula_version": ov["formula_version"],
                "sentiment_score": ov["sentiment_score"],
                "sentiment_stage": ov["sentiment_stage"],
                "sentiment_stage_label": ov["sentiment_stage_label"],
                "sentiment_quality": ov["sentiment_quality"],
                "sentiment_st_scope": ov["sentiment_st_scope"],
                "snapshot_id": ov["snapshot_id"],
                "blink_rate": ov["blink_rate"],
                "prev_zt_avg_pct": ov["prev_zt_avg_pct"],
                "sentiment_components": ov["sentiment_components"],
                "sentiment_missing_reasons": ov["sentiment_missing_reasons"],
                "up_count": ov["up_count"],
                "down_count": ov["down_count"],
                "limit_up_count": ov["limit_up_count"],
                "limit_down_count": ov["limit_down_count"],
                "broken_count": ov["broken_count"],
            }
            rows.append(row)
            continue
        if "quotes" in (day if isinstance(day, Mapping) else {}) or "pools" in (day if isinstance(day, Mapping) else {}):
            ov = build_overview(day, version=version, st_scope=st_scope)
            row = {
                "trade_date": ov["trade_date"],
                "formula_version": ov["formula_version"],
                "sentiment_score": ov["sentiment_score"],
                "sentiment_stage": ov["sentiment_stage"],
                "sentiment_stage_label": ov["sentiment_stage_label"],
                "sentiment_quality": ov["sentiment_quality"],
                "sentiment_st_scope": ov["sentiment_st_scope"],
                "snapshot_id": ov["snapshot_id"],
                "prev_zt_avg_pct": ov["prev_zt_avg_pct"],
                "sentiment_components": ov["sentiment_components"],
                "sentiment_missing_reasons": ov["sentiment_missing_reasons"],
                "up_count": ov["up_count"],
                "down_count": ov["down_count"],
                "limit_up_count": ov["limit_up_count"],
                "limit_down_count": ov["limit_down_count"],
                "broken_count": ov["broken_count"],
            }
            rows.append(row)
            continue
        data = _infer_counts_input(day, st_scope)
        res = compute_sentiment(data, version)
        row = {"trade_date": data["trade_date"], **res}
        row["up_count"] = data["up_count"]
        row["down_count"] = data["down_count"]
        row["limit_up_count"] = data["limit_up_count"]
        row["limit_down_count"] = data["limit_down_count"]
        row["broken_count"] = data["broken_count"]
        rows.append(row)

    calculable = sum(1 for row in rows if row.get("sentiment_score") is not None)
    partial_days = sum(
        1 for row in rows if row.get("sentiment_score") is None and row.get("sentiment_quality") == "partial"
    )
    missing_days = sum(
        1 for row in rows if row.get("sentiment_score") is None and row.get("sentiment_quality") == "missing"
    )
    return {
        "rows": rows,
        "total_days": len(rows),
        "calculable_days": calculable,
        "partial_days": partial_days,
        "missing_days": missing_days,
        "intraday_reconstructible": False,
        "note": "Daily sentiment is recomputed only from complete daily inputs; missing historical intraday curves are never fabricated.",
    }
