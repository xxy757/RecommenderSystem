"""Offline market history, point-in-time signals and a bounded SQLite hand-off."""

import argparse
import hashlib
import json
import math
import os
import shutil
import sqlite3
import uuid
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import NamedTuple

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


def base_tables(db, root, end, daily_file="daily-k"):
    # All dates below are Shanghai session dates. Preserve the original files untouched.
    db.execute(
        """
        CREATE OR REPLACE TABLE bars AS
        SELECT (epoch_ms(date_ms::BIGINT)+INTERVAL 8 HOUR)::DATE AS trade_date,
               thscode, open_price, high_price, low_price, close_price, volume, turnover
        FROM read_parquet(?) WHERE date_ms<=? AND adjusted='none' AND "interval"='1d'
    """,
        [str(dump_file(root, daily_file)), midnight(end)],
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


def bars(db, root, end):
    base_tables(db, root, end)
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


DEFAULT_HOLD_DAYS = 10
DEFAULT_SHORT_DAYS = 5
DEFAULT_SHORT_GAIN = 20.0
DEFAULT_LONG_DAYS = 10
DEFAULT_LONG_GAIN = 30.0
VERSION_ROLLING_V1 = "focus.rolling.v1"


class FocusRuleConfig(NamedTuple):
    hold_days: int = DEFAULT_HOLD_DAYS
    short_days: int = DEFAULT_SHORT_DAYS
    short_gain: float = DEFAULT_SHORT_GAIN
    long_days: int = DEFAULT_LONG_DAYS
    long_gain: float = DEFAULT_LONG_GAIN


def _env_positive_int(environ, key, default):
    raw = str((environ or os.environ).get(key, "")).strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _env_positive_float(environ, key, default):
    raw = str((environ or os.environ).get(key, "")).strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def resolve_focus_rules(
    rules=None,
    *,
    hold_days=None,
    short_days=None,
    short_gain=None,
    long_days=None,
    long_gain=None,
    environ=None,
):
    """Resolve configurable rolling rules from defaults, env, rules object, and overrides."""
    env = os.environ if environ is None else environ
    base = FocusRuleConfig(
        hold_days=_env_positive_int(env, "HUB_FOCUS_DAYS", DEFAULT_HOLD_DAYS),
        short_days=_env_positive_int(env, "HUB_SHORT_DAYS", DEFAULT_SHORT_DAYS),
        short_gain=_env_positive_float(env, "HUB_SHORT_GAIN_PCT", DEFAULT_SHORT_GAIN),
        long_days=_env_positive_int(env, "HUB_LONG_DAYS", DEFAULT_LONG_DAYS),
        long_gain=_env_positive_float(env, "HUB_LONG_GAIN_PCT", DEFAULT_LONG_GAIN),
    )
    if rules is not None:
        if isinstance(rules, FocusRuleConfig):
            base = rules
        elif isinstance(rules, Mapping):
            hold = rules.get("hold_days", rules.get("hold", rules.get("focus_days")))
            gains = rules.get("gains")
            sd = rules.get("short_days")
            sg = rules.get("short_gain", rules.get("short_gain_pct"))
            ld = rules.get("long_days")
            lg = rules.get("long_gain", rules.get("long_gain_pct"))
            if gains is not None:
                gains = list(gains)
                if len(gains) >= 1:
                    sd = gains[0][0] if sd is None else sd
                    sg = gains[0][1] if sg is None else sg
                if len(gains) >= 2:
                    ld = gains[1][0] if ld is None else ld
                    lg = gains[1][1] if lg is None else lg
            base = FocusRuleConfig(
                hold_days=int(hold) if hold is not None else base.hold_days,
                short_days=int(sd) if sd is not None else base.short_days,
                short_gain=float(sg) if sg is not None else base.short_gain,
                long_days=int(ld) if ld is not None else base.long_days,
                long_gain=float(lg) if lg is not None else base.long_gain,
            )
        elif isinstance(rules, (tuple, list)) and len(rules) == 5:
            base = FocusRuleConfig(
                hold_days=int(rules[0]),
                short_days=int(rules[1]),
                short_gain=float(rules[2]),
                long_days=int(rules[3]),
                long_gain=float(rules[4]),
            )
        else:
            # Attribute-based rules (e.g. app.indicators.FocusRules) without importing it.
            hold = getattr(rules, "hold_days", None)
            gains = getattr(rules, "gains", None)
            if hold is not None and gains:
                gains = list(gains)
                base = FocusRuleConfig(
                    hold_days=int(hold),
                    short_days=int(gains[0][0]),
                    short_gain=float(gains[0][1]),
                    long_days=int(gains[1][0]) if len(gains) > 1 else base.long_days,
                    long_gain=float(gains[1][1]) if len(gains) > 1 else base.long_gain,
                )
    return FocusRuleConfig(
        hold_days=int(hold_days) if hold_days is not None else base.hold_days,
        short_days=int(short_days) if short_days is not None else base.short_days,
        short_gain=float(short_gain) if short_gain is not None else base.short_gain,
        long_days=int(long_days) if long_days is not None else base.long_days,
        long_gain=float(long_gain) if long_gain is not None else base.long_gain,
    )


def replay(db, rules=None, *, hold_days=None, short_days=None, short_gain=None, long_days=None, long_gain=None):
    cfg = resolve_focus_rules(
        rules,
        hold_days=hold_days,
        short_days=short_days,
        short_gain=short_gain,
        long_days=long_days,
        long_gain=long_gain,
    )
    hold = int(cfg.hold_days)
    short_d = int(cfg.short_days)
    long_d = int(cfg.long_days)
    sql = f"""
        CREATE OR REPLACE TABLE signals AS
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
        ), gains AS (
            SELECT trade_date,n,split_part(thscode,'.',1) AS ticker,
                   CASE WHEN short_ok THEN 'gain_{short_d}d' ELSE 'gain_{long_d}d' END AS reason
            FROM (
                SELECT *,
                    (count(factor) OVER w_s = {short_d} AND (product(factor) OVER w_s - 1)*100 >= {repr(float(cfg.short_gain))} - 1e-9) AS short_ok,
                    (count(factor) OVER w_l = {long_d} AND (product(factor) OVER w_l - 1)*100 >= {repr(float(cfg.long_gain))} - 1e-9) AS long_ok
                FROM valid
                WINDOW w_s AS (PARTITION BY thscode ORDER BY n ROWS BETWEEN {short_d - 1} PRECEDING AND CURRENT ROW),
                       w_l AS (PARTITION BY thscode ORDER BY n ROWS BETWEEN {long_d - 1} PRECEDING AND CURRENT ROW)
            ) WHERE short_ok OR long_ok
        ), hits AS (
          SELECT trade_date,n,detail->>'ticker' AS ticker,
                 CASE kind WHEN 'limit-up' THEN 'limit_up' WHEN 'limit-break' THEN 'broken' ELSE kind END AS reason
          FROM pools JOIN sessions USING(trade_date)
          WHERE kind IN ('limit-up','limit-break')
          UNION ALL
          SELECT trade_date,n,ticker,reason FROM gains
        )
        SELECT trade_date,n,ticker,first(reason ORDER BY starts_with(reason,'gain'),reason) reason
        FROM hits GROUP BY ALL;

        CREATE OR REPLACE TABLE members AS
        WITH spans AS (
           SELECT *, lead(n,1,n+{hold + 1}) OVER (PARTITION BY ticker ORDER BY n) next_n FROM signals
        )
        SELECT s.n,s.trade_date,t.ticker,t.trade_date AS last_trigger_date,t.reason,
               t.n+{hold}-s.n AS remaining
        FROM spans t, LATERAL range(t.n,least(t.n+{hold + 1},t.next_n)) i(k)
        JOIN sessions s ON s.n=i.k;

        CREATE OR REPLACE TABLE replay AS
        WITH flags AS (
            SELECT n,trade_date,count(kind)=2 AS covered
            FROM sessions LEFT JOIN coverage USING(trade_date)
            WHERE kind IS NULL OR kind IN ('limit-up','limit-break')
            GROUP BY ALL
        ), days AS (
            SELECT s.n,s.trade_date,
                   count(*) FILTER (WHERE f.covered) OVER (ORDER BY s.n ROWS BETWEEN {hold} PRECEDING AND CURRENT ROW)={hold + 1} AS pool_window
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
    """
    db.execute(sql)


VERSION_SENTIMENT_V1 = "market.sentiment.v1"
VERSION_SENTIMENT_V2 = "market.sentiment.v2"
DEFAULT_SENTIMENT_VERSION = VERSION_SENTIMENT_V2
ST_SCOPE_INCLUDE = "include_st"
ST_SCOPE_EXCLUDE = "exclude_st"


def _hist_get(obj, *names, default=None):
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
    return default


def _hist_round(value, digits):
    factor = 10 ** digits
    scaled = value * factor
    if scaled >= 0:
        return math.floor(scaled + 0.5) / factor
    return math.ceil(scaled - 0.5) / factor


def _hist_round2(value):
    return _hist_round(value, 2)


def _hist_round4(value):
    return _hist_round(value, 4)


def _hist_clamp(value):
    return max(0.0, min(100.0, value))


def _hist_normalize_scope(scope):
    return ST_SCOPE_EXCLUDE if str(scope or "").strip() == ST_SCOPE_EXCLUDE else ST_SCOPE_INCLUDE


def _hist_is_st(name):
    return str(name or "").strip().upper().startswith(("ST", "*ST", "SST", "S*ST"))


def _hist_classify_stage(score):
    if score is None:
        return "unavailable", "暂无数据"
    if score < 30:
        return "freezing", "冰点"
    if score < 50:
        return "repair", "修复"
    if score < 70:
        return "ferment", "发酵"
    return "climax", "高潮"


def _hist_compute_sentiment(data, version):
    if not version:
        version = DEFAULT_SENTIMENT_VERSION
    scope = _hist_normalize_scope(data.get("st_scope"))
    up = int(data.get("up_count", 0) or 0)
    down = int(data.get("down_count", 0) or 0)
    lu = int(data.get("limit_up_count", 0) or 0)
    ld = int(data.get("limit_down_count", 0) or 0)
    br = int(data.get("broken_count", 0) or 0)
    breadth_known = bool(data.get("breadth_known"))
    lu_known = bool(data.get("limit_up_known"))
    ld_known = bool(data.get("limit_down_known"))
    br_known = bool(data.get("broken_known"))
    prev_raw = data.get("prev_zt_avg_pct")
    prev_known = bool(data.get("prev_zt_known")) and prev_raw is not None
    snapshot_id = str(data.get("snapshot_id", "") or "")
    if version == VERSION_SENTIMENT_V1:
        breadth = up / (up + down) * 100.0 if breadth_known and up + down > 0 else 50.0
        limit = lu / (lu + ld) * 100.0 if lu_known and ld_known and lu + ld > 0 else 50.0
        blink = _hist_round4(br / (lu + br)) if lu_known and br_known and lu + br > 0 else 0.0
        seal = (1.0 - blink) * 100.0
        prev_avg = float(prev_raw) if prev_known else 0.0
        prev = _hist_clamp(50.0 + prev_avg * 8.0)
        score = _hist_round2(_hist_clamp(0.35 * breadth + 0.25 * limit + 0.20 * seal + 0.20 * prev))
        stage, label = _hist_classify_stage(score)
        return {
            "formula_version": VERSION_SENTIMENT_V1,
            "sentiment_score": score,
            "sentiment_stage": stage,
            "sentiment_stage_label": label,
            "sentiment_quality": "complete",
            "sentiment_st_scope": scope,
            "snapshot_id": snapshot_id,
            "blink_rate": blink,
            "prev_zt_avg_pct": prev_avg,
            "sentiment_components": {
                "breadth_score": breadth,
                "limit_strength_score": limit,
                "seal_success_score": seal,
                "prev_zt_premium_score": prev,
            },
            "sentiment_missing_reasons": [],
        }
    reasons = []
    breadth = limit = seal = prev = blink = prev_avg = None
    if not breadth_known:
        reasons.append("breadth_missing")
    elif up + down <= 0:
        reasons.append("breadth_zero_denominator")
    else:
        breadth = up / (up + down) * 100.0
    if not lu_known or not ld_known:
        reasons.append("limit_pool_missing")
    elif lu + ld <= 0:
        reasons.append("limit_pool_zero_denominator")
    else:
        limit = lu / (lu + ld) * 100.0
    if not lu_known or not br_known:
        reasons.append("seal_pool_missing")
    elif lu + br <= 0:
        reasons.append("seal_pool_zero_denominator")
    else:
        blink = _hist_round4(br / (lu + br))
        seal = (1.0 - blink) * 100.0
    if not prev_known:
        reasons.append("prev_zt_missing")
    else:
        prev_avg = _hist_round2(float(prev_raw))
        prev = _hist_clamp(50.0 + 8.0 * prev_avg)
    valid = sum(value is not None for value in (breadth, limit, seal, prev))
    quality = "complete" if valid == 4 else ("partial" if valid > 0 else "missing")
    score = None
    if valid == 4:
        score = _hist_round2(_hist_clamp(0.35 * breadth + 0.25 * limit + 0.20 * seal + 0.20 * prev))
    stage, label = _hist_classify_stage(score)
    return {
        "formula_version": VERSION_SENTIMENT_V2,
        "sentiment_score": score,
        "sentiment_stage": stage,
        "sentiment_stage_label": label,
        "sentiment_quality": quality,
        "sentiment_st_scope": scope,
        "snapshot_id": snapshot_id,
        "blink_rate": blink,
        "prev_zt_avg_pct": prev_avg,
        "sentiment_components": {
            "breadth_score": breadth,
            "limit_strength_score": limit,
            "seal_success_score": seal,
            "prev_zt_premium_score": prev,
        },
        "sentiment_missing_reasons": [] if valid == 4 else reasons,
    }


def _hist_num(obj, name, default=0.0):
    value = _hist_get(obj, name, default=default)
    return default if value is None else float(value)


def _hist_str(obj, name, default=""):
    value = _hist_get(obj, name, default=default)
    return default if value is None else str(value)


def _hist_limit_threshold(code, name):
    upper = str(name or "").strip().upper()
    if upper.startswith(("ST", "*ST", "SST", "S*ST")):
        return 4.8
    c = str(code or "").strip()
    if c.startswith(("300", "301", "688", "689")):
        return 19.6
    if c.startswith(("8", "4")) or c.startswith("92"):
        return 29.4
    return 9.8


def _hist_is_at_limit_up(q):
    price = _hist_num(q, "price")
    if price <= 0:
        return False
    limit_up = _hist_num(q, "limit_up_price")
    if limit_up > 0:
        return price >= limit_up - 0.005
    return _hist_num(q, "pct_change") >= _hist_limit_threshold(_hist_str(q, "code"), _hist_str(q, "name"))


def _hist_is_at_limit_down(q):
    price = _hist_num(q, "price")
    if price <= 0:
        return False
    limit_down = _hist_num(q, "limit_down_price")
    if limit_down > 0:
        return price <= limit_down + 0.005
    return _hist_num(q, "pct_change") <= -_hist_limit_threshold(_hist_str(q, "code"), _hist_str(q, "name"))


def _hist_touched_broken(q):
    price = _hist_num(q, "price")
    high = _hist_num(q, "high")
    pre_close = _hist_num(q, "pre_close")
    if price <= 0 or high <= 0 or pre_close <= 0 or _hist_is_at_limit_up(q):
        return False
    limit_up = _hist_num(q, "limit_up_price")
    if limit_up > 0:
        return high >= limit_up - 0.005
    return (high - pre_close) / pre_close * 100.0 >= _hist_limit_threshold(_hist_str(q, "code"), _hist_str(q, "name"))


def _hist_build_overview(raw, version, st_scope):
    raw = raw if isinstance(raw, Mapping) else {}
    scope = _hist_normalize_scope(st_scope if st_scope is not None else raw.get("st_scope", ST_SCOPE_INCLUDE))
    raw_quotes = list(raw.get("quotes") or [])
    raw_pools = raw.get("pools") or {}
    raw_known = raw.get("pool_known") or {}
    names = {}
    for q in raw_quotes:
        code = _hist_str(q, "code")
        if code:
            names[code] = _hist_str(q, "name")
    for items in raw_pools.values():
        for it in items or []:
            code = _hist_str(it, "code")
            if code and not names.get(code):
                names[code] = _hist_str(it, "name")

    def allowed(code, fallback=""):
        if scope != ST_SCOPE_EXCLUDE:
            return True
        return not _hist_is_st(fallback or names.get(code, ""))

    quotes = {}
    for q in raw_quotes:
        quotes[_hist_str(q, "code")] = q
    labels = ["跌停", "<-7%", "-7~-5%", "-5~-3%", "-3~0%", "平", "0~3%", "3~5%", "5~7%", ">7%", "涨停"]
    distribution = [{"label": label, "count": 0} for label in labels]
    up = down = flat = valid_quotes = 0
    total_amount = 0.0
    lu_quotes, ld_quotes, br_quotes = set(), set(), set()
    for code, q in quotes.items():
        if not allowed(code, _hist_str(q, "name")) or _hist_num(q, "price") <= 0:
            continue
        valid_quotes += 1
        total_amount += _hist_num(q, "amount_yuan")
        lu = _hist_is_at_limit_up(q)
        ld = _hist_is_at_limit_down(q)
        if lu:
            lu_quotes.add(code)
        if ld:
            ld_quotes.add(code)
        if _hist_touched_broken(q):
            br_quotes.add(code)
        pct = _hist_num(q, "pct_change")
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

    def filtered_pool(pool_type):
        out = []
        seen = set()
        for item in raw_pools.get(pool_type) or []:
            code = _hist_str(item, "code")
            if code in seen or not allowed(code, _hist_str(item, "name")):
                continue
            seen.add(code)
            out.append(item)
        return out

    lu_items = filtered_pool("limit_up")
    br_items = filtered_pool("broken")
    ld_items = filtered_pool("limit_down")
    prev_items = filtered_pool("prev_limit_up")
    def pool_known(pool_type):
        return bool(raw_known.get(pool_type)) or len(raw_pools.get(pool_type) or []) > 0
    lu_known = pool_known("limit_up")
    ld_known = pool_known("limit_down")
    br_known = pool_known("broken")
    lu_set = {_hist_str(it, "code") for it in lu_items} if lu_known else set(lu_quotes)
    ld_set = {_hist_str(it, "code") for it in ld_items} if ld_known else set(ld_quotes)
    br_set = {_hist_str(it, "code") for it in br_items} if br_known else set(br_quotes)
    for code in br_set:
        lu_set.discard(code)
    max_board = 0
    if lu_known:
        for it in lu_items:
            if _hist_str(it, "code") in lu_set:
                max_board = max(max_board, int(_hist_get(it, "board_height", default=0) or 0))
    prev_avg = 0.0
    prev_ptr = None
    prev_count = len(prev_items)
    if prev_count > 0:
        prev_avg = _hist_round2(sum(_hist_num(it, "pct_change") for it in prev_items) / prev_count)
        prev_ptr = prev_avg
    lu_count, ld_count, br_count = len(lu_set), len(ld_set), len(br_set)
    blink_rate = _hist_round4(br_count / (lu_count + br_count)) if lu_count + br_count > 0 else 0.0
    data = {
        "up_count": up,
        "down_count": down,
        "flat_count": flat,
        "breadth_known": valid_quotes > 0,
        "limit_up_count": lu_count,
        "limit_down_count": ld_count,
        "broken_count": br_count,
        "limit_up_known": lu_known or valid_quotes > 0,
        "limit_down_known": ld_known or valid_quotes > 0,
        "broken_known": br_known or valid_quotes > 0,
        "prev_zt_avg_pct": prev_ptr,
        "prev_zt_known": prev_count > 0,
        "prev_zt_count": prev_count,
        "st_scope": scope,
        "snapshot_id": _hist_str(raw, "snapshot_id"),
        "trade_date": _hist_str(raw, "trade_date"),
    }
    result = _hist_compute_sentiment(data, version)
    return {
        "trade_date": data["trade_date"],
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
        "total_amount_yi": _hist_round2(total_amount / 1e8),
        "distribution": distribution,
        **result,
    }


def _hist_infer_counts(day, default_scope):
    data = {
        "trade_date": str(_hist_get(day, "trade_date", "date", default="") or ""),
        "snapshot_id": str(_hist_get(day, "snapshot_id", default="") or ""),
        "time_label": str(_hist_get(day, "time_label", default="") or ""),
        "st_scope": _hist_normalize_scope(_hist_get(day, "st_scope", default=default_scope)),
    }
    for name in ("up_count", "down_count", "flat_count", "limit_up_count", "limit_down_count", "broken_count", "prev_zt_count"):
        data[name] = int(_hist_get(day, name, default=0) or 0)
    prev_raw = _hist_get(day, "prev_zt_avg_pct", default=None)
    data["prev_zt_avg_pct"] = None if prev_raw is None else float(prev_raw)
    for flag, inferred in (
        ("breadth_known", ("up_count", "down_count")),
        ("limit_up_known", ("limit_up_count",)),
        ("limit_down_known", ("limit_down_count",)),
        ("broken_known", ("broken_count",)),
    ):
        explicit = _hist_get(day, flag, default=None)
        if explicit is not None:
            data[flag] = bool(explicit)
        else:
            data[flag] = any(_hist_get(day, name, default=None) is not None for name in inferred)
    explicit_prev = _hist_get(day, "prev_zt_known", default=None)
    if explicit_prev is not None:
        data["prev_zt_known"] = bool(explicit_prev)
    else:
        data["prev_zt_known"] = data["prev_zt_avg_pct"] is not None
    return data


def compute_daily_sentiment_rows(daily_inputs, version=DEFAULT_SENTIMENT_VERSION, st_scope=ST_SCOPE_INCLUDE):
    """Recompute daily sentiment rows from explicit daily inputs without fabricating intraday."""
    rows = []
    for day in daily_inputs or []:
        raw = _hist_get(day, "overview_inputs", default=None)
        if isinstance(raw, Mapping) or (raw is not None and hasattr(raw, "quotes")):
            ov = _hist_build_overview(raw, version, st_scope)
            trade_date = _hist_get(day, "trade_date", default=ov.get("trade_date", ""))
            row = {key: ov[key] for key in (
                "formula_version", "sentiment_score", "sentiment_stage", "sentiment_stage_label",
                "sentiment_quality", "sentiment_st_scope", "snapshot_id", "blink_rate",
                "prev_zt_avg_pct", "sentiment_components", "sentiment_missing_reasons",
                "up_count", "down_count", "limit_up_count", "limit_down_count", "broken_count",
            )}
            row["trade_date"] = str(trade_date or ov.get("trade_date", ""))
            rows.append(row)
            continue
        if isinstance(day, Mapping) and ("quotes" in day or "pools" in day):
            ov = _hist_build_overview(day, version, st_scope)
            row = {key: ov[key] for key in (
                "formula_version", "sentiment_score", "sentiment_stage", "sentiment_stage_label",
                "sentiment_quality", "sentiment_st_scope", "snapshot_id", "blink_rate",
                "prev_zt_avg_pct", "sentiment_components", "sentiment_missing_reasons",
                "up_count", "down_count", "limit_up_count", "limit_down_count", "broken_count",
            )}
            row["trade_date"] = ov["trade_date"]
            rows.append(row)
            continue
        data = _hist_infer_counts(day, st_scope)
        result = _hist_compute_sentiment(data, version)
        row = {"trade_date": data["trade_date"], **result}
        for name in ("up_count", "down_count", "limit_up_count", "limit_down_count", "broken_count"):
            row[name] = data[name]
        rows.append(row)
    calculable = sum(1 for row in rows if row.get("sentiment_score") is not None)
    partial_days = sum(1 for row in rows if row.get("sentiment_score") is None and row.get("sentiment_quality") == "partial")
    missing_days = sum(1 for row in rows if row.get("sentiment_score") is None and row.get("sentiment_quality") == "missing")
    return {
        "rows": rows,
        "total_days": len(rows),
        "calculable_days": calculable,
        "partial_days": partial_days,
        "missing_days": missing_days,
        "intraday_reconstructible": False,
        "note": "Daily sentiment is recomputed only from complete daily inputs; missing historical intraday curves are never fabricated.",
    }


backfill_daily_sentiment = compute_daily_sentiment_rows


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
    rules=None,
    hold_days=None,
    short_days=None,
    short_gain=None,
    long_days=None,
    long_gain=None,
):
    """Build into an immutable revision directory, then publish atomically."""
    root = Path(root)
    batch = batch_dir(root, end, revision)
    if raw_root is None:
        raw = batch if is_batch_dir(batch) else root
    else:
        raw = Path(raw_root)
    rule_cfg = resolve_focus_rules(
        rules,
        hold_days=hold_days,
        short_days=short_days,
        short_gain=short_gain,
        long_days=long_days,
        long_gain=long_gain,
    )
    params = {
        "end": str(end),
        "revision": str(revision),
        "depth": int(depth),
        "source": str(source),
        "raw_root": str(raw.resolve()),
        "hold_days": rule_cfg.hold_days,
        "short_days": rule_cfg.short_days,
        "short_gain": rule_cfg.short_gain,
        "long_days": rule_cfg.long_days,
        "long_gain": rule_cfg.long_gain,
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
                if tuple(rule_cfg) == (DEFAULT_HOLD_DAYS, DEFAULT_SHORT_DAYS, DEFAULT_SHORT_GAIN, DEFAULT_LONG_DAYS, DEFAULT_LONG_GAIN):
                    replay(db)
                else:
                    replay(db, rule_cfg)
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
    parser.add_argument("--focus-days", type=int, default=None)
    parser.add_argument("--short-days", type=int, default=None)
    parser.add_argument("--short-gain", type=float, default=None)
    parser.add_argument("--long-days", type=int, default=None)
    parser.add_argument("--long-gain", type=float, default=None)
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
        hold_days=args.focus_days,
        short_days=args.short_days,
        short_gain=args.short_gain,
        long_days=args.long_days,
        long_gain=args.long_gain,
    )


if __name__ == "__main__":
    main()
