"""Recompute the last 241 complete observations from raw prices and pool pages."""

from collections import defaultdict
from datetime import datetime
from math import prod
from pathlib import Path

import duckdb

import history_build
from history_build import pool_rows
from history_source import KINDS, ROOT, SH, dump_file, midnight


def verify(root=ROOT, rules=None):
    root = Path(root)
    cfg = history_build.resolve_focus_rules(rules)
    warmup = max(cfg.short_days, cfg.long_days, 1)
    gain_rules = [
        (cfg.short_days, 1 + cfg.short_gain / 100.0),
        (cfg.long_days, 1 + cfg.long_gain / 100.0),
    ]
    compare_from = max(20, 2 * warmup)
    resolved = history_build.resolve_current(root)
    raw_root = Path(resolved["raw_root"])
    db = duckdb.connect(str(resolved["duckdb"]), read_only=True)
    days = [
        str(d[0])
        for d in db.execute(
            "select trade_date from sessions order by trade_date desc limit 261"
        ).fetchall()
    ][::-1]
    if not days:
        return {"sessions": 0, "member_days": 0, "inconsistent_days": 0}
    threshold = days[20] if len(days) > 20 else days[0]
    got = defaultdict(dict)
    for d, t, last in db.execute(
        "select trade_date,ticker,last_trigger_date from members where trade_date>=?",
        [threshold],
    ).fetchall():
        got[str(d)][t] = str(last)
    actions = defaultdict(lambda: (0.0, 0.0, 0.0, 0.0))
    adjustment_file = str(dump_file(raw_root, "adjustment-factors"))
    adjustment_columns = {
        row[0]
        for row in db.execute(
            "describe select * from read_parquet(?)", [adjustment_file]
        ).fetchall()
    }
    ticker_expr = (
        "ticker" if "ticker" in adjustment_columns else "split_part(thscode,'.',1)"
    )
    acts = db.execute(
        f"select distinct ex_date_ms, {ticker_expr}, dividend_per_share,per_share_bonus,allotment_ratio,allotment_price from read_parquet(?) where ex_date_ms>=?",
        [adjustment_file, midnight(days[0])],
    ).fetchall()
    for stamp, c, d, b, a, p in acts:
        k = (str(datetime.fromtimestamp(stamp / 1000, SH).date()), c)
        div, bonus, allot, paid = actions[k]
        actions[k] = (div + d, bonus + b, allot + a, paid + a * p)
    latest = {}
    prices = defaultdict(list)
    cursor = db.execute(
        "select (epoch_ms(date_ms::bigint)+interval 8 hour)::date, thscode,close_price from read_parquet(?) where date_ms>=? order by 1",
        [str(dump_file(raw_root, "daily-k")), midnight(days[0])],
    )
    while block := cursor.fetchmany(50000):
        for day, code, close in block:
            ticker = code.split(".")[0]
            prices[str(day)].append((ticker, close))
    prev = {}
    ratios = defaultdict(list)
    mismatches = 0
    for n, day in enumerate(days):
        today = dict(prices[day])
        for t, close in today.items():
            if t in prev:
                d, b, a, p = actions.get((day, t), (0, 0, 0, 0))
                ratios[t].append(close * (1 + a + b) / (prev[t] - d + p))
            else:
                ratios[t] = []
            if n >= warmup:
                for k, m in gain_rules:
                    if len(ratios[t]) >= k and prod(ratios[t][-k:]) >= m - 1e-11:
                        latest[t] = n
        if n >= warmup:
            for tag in KINDS[:2]:
                for r in pool_rows(raw_root, tag, day):
                    latest[r["ticker"]] = n
        if n >= compare_from:
            active = {t: days[s] for t, s in latest.items() if n - s <= cfg.hold_days}
            if active != got[day]:
                mismatches += 1
                print(day, len(active), len(got[day]))
        prev = today
    return {
        "sessions": len(got),
        "member_days": sum(map(len, got.values())),
        "inconsistent_days": mismatches,
    }


if __name__ == "__main__":
    summary = verify()
    print(
        "sessions",
        summary["sessions"],
        "member-days",
        summary["member_days"],
        "inconsistent days",
        summary["inconsistent_days"],
    )
    assert summary["sessions"] == 241 and summary["inconsistent_days"] == 0
