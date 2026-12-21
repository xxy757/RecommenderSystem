"""Recompute the last 241 complete observations from raw prices and pool pages."""

from collections import defaultdict
from datetime import datetime
from math import prod

import duckdb

from history_build import pool_rows
from history_source import KINDS, ROOT, SH, midnight

db = duckdb.connect(str(ROOT / "market.duckdb"), read_only=True)
days = [
    str(d[0])
    for d in db.execute(
        "select trade_date from sessions order by trade_date desc limit 261"
    ).fetchall()
][::-1]
got = defaultdict(dict)
for d, t, last in db.execute(
    "select trade_date,ticker,last_trigger_date from members where trade_date>=?",
    [days[20]],
).fetchall():
    got[str(d)][t] = str(last)
actions = defaultdict(lambda: (0.0, 0.0, 0.0, 0.0))
acts = db.execute(
    "select distinct ex_date_ms, ticker, dividend_per_share,per_share_bonus,allotment_ratio,allotment_price from read_parquet(?) where ex_date_ms>=?",
    [str(ROOT / "adjustment-factors.parquet"), midnight(days[0])],
).fetchall()
for stamp, c, d, b, a, p in acts:
    k = (str(datetime.fromtimestamp(stamp / 1000, SH).date()), c)
    div, bonus, allot, paid = actions[k]
    actions[k] = (div + d, bonus + b, allot + a, paid + a * p)
latest = {}
prices = defaultdict(list)
cursor = db.execute(
    "select (epoch_ms(date_ms::bigint)+interval 8 hour)::date, thscode,close_price from read_parquet(?) where date_ms>=? order by 1",
    [str(ROOT / "daily-k.parquet"), midnight(days[0])],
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
        if n >= 10:
            for k, m in ((5, 1.2), (10, 1.3)):
                if len(ratios[t]) >= k and prod(ratios[t][-k:]) >= m - 1e-11:
                    latest[t] = n
    if n >= 10:
        for tag in KINDS[:2]:
            for r in pool_rows(ROOT, tag, day):
                latest[r["ticker"]] = n
    if n >= 20:
        active = {t: days[s] for t, s in latest.items() if n - s <= 10}
        if active != got[day]:
            mismatches += 1
            print(day, len(active), len(got[day]))
    prev = today
print(
    "sessions",
    len(got),
    "member-days",
    sum(map(len, got.values())),
    "inconsistent days",
    mismatches,
)

assert len(got) == 241 and mismatches == 0
