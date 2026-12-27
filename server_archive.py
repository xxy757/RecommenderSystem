"""Resumable HiThink JSON archive, run under the history vault lock on the server."""

import argparse
import json
import os
import shutil
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta

import duckdb

from history_source import SH, Source, midnight, request_key
from server_history import CONFIG, DATABASE, ROOT, VAULT

A = "a-share/"
S = A + "special-data/"
I = "a-share-index/"
N = "news/"


class StopBatch(Exception):
    """Leave completed requests committed for the next invocation."""


class Archive:
    def __init__(self, db, source, batch, budget, reserve):
        self.db, self.src, self.batch = db, source, batch
        self.budget, self.reserve = budget, reserve
        self.calls = 0
        self.stats = Counter()
        self.denied = set()
        self.last_code = None
        self.failed_keys = set()
        # The raw JSON column grows to gigabytes. Only load cached bodies that
        # are needed to follow a cursor, resolve symbols or validate a page.
        self.saved = {
            row[0]
            for row in db.execute(
                "SELECT path FROM source_files WHERE starts_with(path,?)",
                [f"extra/{batch}/"],
            ).fetchall()
        }

    def get(self, path, *, reuse_body=True, **args):
        self.last_code = None
        name = f"extra/{self.batch}/{path}/{request_key('extra', path, args)}.json"
        if name in self.saved:
            self.stats["reused"] += 1
            if not reuse_body:
                return None
            row = self.db.execute(
                "SELECT payload FROM source_files WHERE path=?", [name]
            ).fetchone()
            cached = json.loads(row[0])["data"]
            if not (
                isinstance(cached, dict) and cached.get("data_status") == "not_ready"
            ):
                return cached
            self.db.execute(
                "UPDATE source_files SET path=? WHERE path=?",
                ["pending/" + datetime.now(SH).isoformat() + "/" + name, name],
            )
            self.saved.discard(name)
        if name in self.failed_keys or path in self.denied:
            return None
        if self.calls >= self.budget:
            raise StopBatch("request budget")
        if shutil.disk_usage(self.src.root).free <= self.reserve:
            raise StopBatch("vault reserve reached")
        self.calls += 1
        if self.calls % 100 == 0:
            print("progress", self.calls, dict(self.stats), flush=True)
        data = self.src.read(path, **args)
        status, code = self.src.local.result
        self.last_code = code
        if data is None:
            self.failed_keys.add(name)
            captured = datetime.now(SH).isoformat()
            self.db.execute(
                "INSERT INTO source_files VALUES (?,?)",
                [
                    f"errors/{captured}/{name}",
                    json.dumps(
                        {
                            "endpoint": path,
                            "params": args,
                            "http": status,
                            "code": code,
                            "received": captured,
                        }
                    ),
                ],
            )
            self.stats[f"{path} HTTP {status} code {code}"] += 1
            if code == 2003:
                self.denied.add(path)
                self.src.stop.clear()
            elif self.src.stop.is_set():
                raise StopBatch("quota or authentication")
            return None
        if isinstance(data, dict):
            if data.get("was_truncated") or data.get("data_status") == "not_ready":
                self.stats[path + " partial"] += 1
            requested = args.get("date")
            if (
                requested
                and data.get("trade_date", data.get("date", requested)) != requested
            ):
                self.stats[path + " date mismatch"] += 1
        item = {
            "endpoint": path,
            "params": args,
            "received": datetime.now(SH).isoformat(),
            "data": data,
        }
        self.db.execute(
            "INSERT INTO source_files VALUES (?,?)",
            [name, json.dumps(item, ensure_ascii=False)],
        )
        self.saved.add(name)
        self.stats["saved"] += 1
        return data


def chunks(codes, size):
    for pos in range(0, len(codes), size):
        yield ",".join(codes[pos : pos + size])


def pages(a, path, size, **args):
    page, total = 1, 0
    while True:
        data = a.get(path, page=page, size=size, **args)
        if not data:
            a.stats[path + " incomplete"] += 1
            return
        meta = data.get("pagination") or {}
        if (
            meta.get("page") != page
            or not ("has_next" in meta or "pages" in meta)
            or (
                args.get("date")
                and data.get("trade_date", args["date"]) != args["date"]
            )
        ):
            a.stats[path + " mismatch"] += 1
            return
        rows = data.get("item", data.get("items", []))
        total += len(rows)
        yield from rows
        if not meta.get("has_next", page < (meta.get("pages") or 1)):
            if meta.get("total") not in (None, total):
                a.stats[path + " incomplete"] += 1
            return
        if not rows:
            a.stats[path + " incomplete"] += 1
            return
        page += 1


def core(a, day):
    for kind in ("a-share", "a-share-index"):
        a.get("meta/tickers/list", asset_type=kind, limit=10000, offset=0)
    a.get(A + "calendar/trading-days")
    a.get(A + "prices/snapshot", limit=10000, offset=0)
    for tag in ("cn_concept", "industry", "region", "tszs"):
        a.get(I + "catalog/ths-index-list", tag=tag)
    for kind in ("org", "hot_money"):
        a.get(S + "dragon-tiger-list", date=day, board_type=kind)
    for name in (
        "auction-opportunity-dates",
        "anomaly-analysis-list",
        "limit-up-ladder",
    ):
        a.get(S + name)
    a.get(S + "limit-up-statistics", date=day)
    a.get(A + "auction/short-term-benchmark", date=day)
    for name in ("skyrocket-list", "hot-stock-list"):
        for period in ("day", "hour"):
            a.get(S + name, period=period, limit=100)
    a.get(S + "hot-stock-list-history", date=day)
    a.get(N + "anomaly/analysis", begin_date=day, end_date=day)
    for tag in (21103, 34843, 21111):
        a.get(N + "flash/list", tag_id=tag, seq="0")
    a.get(N + "topic/hot-list", limit=10)
    for market in ("sh_sz", "bj"):
        for status in ("upcoming", "subscribable", "awaiting_listing"):
            a.get(A + "ipo/calendar-list", market=market, status=status)
    for state in ("current", "history"):
        list(pages(a, S + "abnormal-monitor-list", 30, state=state))
    list(pages(a, S + "auction-stock-opportunities", 20, date=day))


def roster(a, kind):
    result = []
    while True:
        rows = (
            a.get("meta/tickers/list", asset_type=kind, limit=10000, offset=len(result))
            or {}
        ).get("item", [])
        result.extend(r["thscode"] for r in rows)
        if len(rows) < 10000:
            return sorted(set(result))


def stock_news(a, code):
    notices = a.get(N + "notice/list", thscode=code, ctime="0", limit=100)
    a.get(N + "stock/timeline-list", thscode=code, offset="first", size=100)
    if notices and notices.get("items"):
        a.get(N + "notice/detail", seq=str(notices["items"][0]["seq"]))


def news_page(a, tag, seq):
    return (a.get(N + "flash/list", tag_id=tag, seq=seq) or {}).get("items", [])


def listed_codes(a, day):
    """Fill a missing suffix only from the confirmed A-share roster."""
    rows = a.db.execute(
        "select distinct value->>'thscode',value->>'ticker' from dragons,json_each(detail,'$.stock_items') where trade_date=?",
        [day],
    ).fetchall()
    codes = {v for v, _ in rows if v}
    if any(not v for v, _ in rows):
        lookup = {v.split(".")[0]: v for v in roster(a, "a-share")}
        for v, code in rows:
            if not v and code in lookup:
                codes.add(lookup[code])
            elif not v:
                a.stats["unmapped dragon symbol"] += 1
    return sorted(codes)


def details(a, day):
    stocks = roster(a, "a-share")
    indices = roster(a, "a-share-index")
    symbols = listed_codes(a, day)
    start = midnight((date.fromisoformat(day) - timedelta(days=365)).isoformat())
    for kind in ("income-statements", "balance-sheets", "cash-flow-statements"):
        a.get(
            A + "financials/" + kind + "-batch",
            thscodes=",".join(stocks[:10]),
            period="quarterly",
            limit=20,
        )
    for code in symbols[:1]:
        stock_news(a, code)
        a.get(A + "financials/indicators", thscode=code, report=last_report(day))
        a.get(
            S + "hot-stock-rank-trend",
            thscode=code,
            start_date=day[:4] + "-01-01",
            end_date=day,
        )
    for tag in (21103, 34843, 21111):
        batch = news_page(a, tag, "0")
        if batch:
            news_article(a, batch[0])
    if indices:
        a.get(
            I + "prices/historical-batch",
            thscodes=",".join(indices[:10]),
            interval="1d",
            start=start,
            end=midnight(day),
        )
        a.get(I + "constituents/ths-stock-list", thscode=indices[0])
    if stocks and datetime.now(SH).date().isoformat() == day:
        a.get(S + "anomaly-analysis-stock", thscodes=",".join(stocks[:50]))
    for group in chunks(indices, 80):
        get_index_batch(a, group)
    for group in chunks(stocks, 100):
        a.get(A + "auction/snapshot", stage="final", thscodes=group)
        a.get(I + "constituents/ths-index-list-by-stock", thscode=group)
    for code in symbols:
        a.get(S + "dragon-tiger-stock-institution", thscode=code, date=day)
    dates = (a.get(S + "auction-opportunity-dates") or {}).get("dates", [])
    for dt in sorted([x for x in dates if x <= day], reverse=True)[:5]:
        cross_section(a, dt)


def news_article(a, item):
    file = (item.get("encoded_url") or "").split("/")[-1]
    if file.endswith(".shtml"):
        a.get(N + "article/detail", encoded_seq=file[:-6], client_type="WEB")


def get_index_batch(a, group, path=I + "prices/snapshot", **args):
    """Isolate rejected symbol groups without throwing away valid peers."""
    data = a.get(path, reuse_body=False, thscodes=group, **args)
    if data is None and a.last_code == 1002 and "," in group:
        parts = group.split(",")
        for half in chunks(parts, (len(parts) + 1) // 2):
            get_index_batch(a, half, path=path, **args)


def cursors(a, path, param, first, following, **args):
    """Pass opaque page markers back without float conversion."""
    cursor = first
    seen = set()
    while cursor not in seen:
        seen.add(cursor)
        params = dict(args)
        if cursor is not None:
            params[param] = cursor
        data = a.get(path, **params)
        if not data:
            return
        yield data
        if data.get("has_more") is False:
            return
        cursor = following(data)
        if not cursor:
            return
    a.stats[path + " repeated cursor"] += 1


def cross_section(a, dt):
    for kind in ("org", "hot_money"):
        a.get(S + "dragon-tiger-list", date=dt, board_type=kind)
    a.get(S + "limit-up-statistics", date=dt)
    a.get(A + "auction/short-term-benchmark", date=dt)
    a.get(S + "hot-stock-list-history", date=dt)
    a.get(N + "anomaly/analysis", begin_date=dt, end_date=dt)
    list(pages(a, S + "auction-stock-opportunities", 20, date=dt))


def history_days(a, day):
    """Archive the date-addressable cross sections before per-stock history."""
    valid = (a.get(S + "auction-opportunity-dates") or {}).get("dates", [])
    for dt in sorted((v for v in valid if v <= day), reverse=True):
        cross_section(a, dt)


def departments(data):
    if isinstance(data, list):
        for item in data:
            yield from departments(item)
    if isinstance(data, dict):
        if data.get("department_id"):
            yield data["department_id"]
        for value in data.values():
            yield from departments(value)


def secondary(a, day):
    """Follow the actual links returned by the bulletin and seat feeds."""
    seats = set()
    for (raw,) in a.db.execute(
        "SELECT payload FROM source_files WHERE starts_with(path,?)",
        [f"extra/{a.batch}/{S}dragon-tiger-stock-institution/"],
    ).fetchall():
        seats.update(departments(json.loads(raw)["data"]))
    for seat in sorted(seats):
        a.get(S + "dragon-tiger-department-classic-record", department_id=seat)
        a.get(
            S + "dragon-tiger-department-history", department_id=seat, page=1, size=30
        )


def topics(a, day):
    for row in cursors(
        a,
        N + "topic/hot-list",
        "cursor",
        None,
        lambda r: r.get("next_cursor"),
        limit=10,
    ):
        if not row.get("items"):
            break


def valuations(a, day):
    """Capture the current valuation fields, not implied historical values."""
    for codes in chunks(roster(a, "a-share"), 100):
        a.get(A + "valuations/snapshot", thscodes=codes)


def bulk(a, day):
    stocks = roster(a, "a-share")
    indices = roster(a, "a-share-index")
    if datetime.now(SH).date().isoformat() == day:
        for group in chunks(stocks, 50):
            a.get(S + "anomaly-analysis-stock", thscodes=group)
    for group in chunks(indices, 10):
        get_index_batch(
            a,
            group,
            path=I + "prices/historical-batch",
            interval="1d",
            start=midnight(
                (date.fromisoformat(day) - timedelta(days=1820)).isoformat()
            ),
            end=midnight(day),
        )
    for group in chunks(stocks, 10):
        for kind in ("income-statements", "balance-sheets", "cash-flow-statements"):
            a.get(
                A + "financials/" + kind + "-batch",
                reuse_body=False,
                thscodes=group,
                period="quarterly",
                limit=20,
            )
    for code in indices:
        a.get(I + "constituents/ths-stock-list", reuse_body=False, thscode=code)


def last_report(day):
    dt = date.fromisoformat(day)
    quarter = (dt.month - 1) // 3
    return f"{dt.year if quarter else dt.year - 1}-{quarter or 4}"


def stock_lists(a, day):
    stocks = roster(a, "a-share")
    ranked = a.db.execute(
        "SELECT value->>'thscode' as symbol FROM dragons,json_each(detail,'$.stock_items') group by 1 order by max(trade_date) desc,1"
    ).fetchall()
    wanted = set(stocks)
    for code in dict.fromkeys([s for (s,) in ranked if s in wanted] + stocks):
        stock_news(a, code)
        a.get(
            S + "hot-stock-rank-trend",
            thscode=code,
            start_date=(datetime.now(SH).date() - timedelta(days=364)).isoformat(),
            end_date=day,
        )
        a.get(
            A + "financials/indicators",
            thscode=code,
            report=last_report(day),
        )


def historical_finance(a, day):
    """Collect earlier report periods separately from the current market sweep."""
    stocks = roster(a, "a-share")
    for group in chunks(stocks, 10):
        for kind in ("income-statements", "balance-sheets", "cash-flow-statements"):
            a.get(
                A + "financials/" + kind + "-batch",
                reuse_body=False,
                thscodes=group,
                period="quarterly",
                start=midnight("1990-01-01"),
                end=midnight(day),
            )
    current = last_report(day)
    for year in range(int(day[:4]), 1989, -1):
        for q in (4, 3, 2, 1):
            report = f"{year}-{q}"
            if report >= current:
                continue
            for code in stocks:
                a.get(A + "financials/indicators", thscode=code, report=report)


def deep_news(a, day):
    for tag in (21103, 34843, 21111):

        def cursor(r):
            return str(r["items"][-1]["seq"]) if r.get("items") else None

        for batch in cursors(a, N + "flash/list", "seq", "0", cursor, tag_id=tag):
            for row in batch.get("items", []):
                news_article(a, row)
    for code in roster(a, "a-share"):
        for data in cursors(
            a,
            N + "notice/list",
            "ctime",
            "0",
            lambda r: r.get("next_ctime") if r.get("items") else None,
            thscode=code,
            limit=100,
        ):
            for row in data.get("items", []):
                a.get(N + "notice/detail", seq=str(row["seq"]))
        for data in cursors(
            a,
            N + "stock/timeline-list",
            "offset",
            "first",
            lambda r: r.get("offset") if r.get("items") else None,
            thscode=code,
            size=100,
        ):
            pass


def seats_history(a, day):
    seats = set()
    for (dt,) in a.db.execute(
        "select trade_date from dragons where trade_date>=? order by 1 desc",
        [datetime.now(SH).date() - timedelta(days=365)],
    ).fetchall():
        for sym in listed_codes(a, dt.isoformat()):
            data = a.get(
                S + "dragon-tiger-stock-institution", thscode=sym, date=dt.isoformat()
            )
            seats.update(departments(data))
    for seat in sorted(seats):
        a.get(S + "dragon-tiger-department-classic-record", department_id=seat)
        list(pages(a, S + "dragon-tiger-department-history", 30, department_id=seat))


STEPS = {
    "core": core,
    "details": details,
    "linked": secondary,
    "valuations": valuations,
    "market": bulk,
    "all-days": history_days,
    "stock": stock_lists,
    "seats": seats_history,
    "news": deep_news,
    "topics": topics,
    "older-reports": historical_finance,
}


def briefings(a, day):
    for tag in (21103, 34843, 21111):
        entries = news_page(a, tag, "0")
        for row in entries:
            news_article(a, row)
        if entries and entries[0].get("create_time_ms"):
            a.get(
                N + "flash/refresh",
                tag_id=tag,
                seq=str(entries[0]["seq"]),
                create_time_ms=entries[0]["create_time_ms"],
            )
    for code in listed_codes(a, day):
        stock_news(a, code)


STEPS["briefings"] = briefings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--budget", type=int, default=1000)
    parser.add_argument(
        "--batch", type=date.fromisoformat, default=datetime.now(SH).date()
    )
    parser.add_argument(
        "--steps",
        nargs="+",
        choices=STEPS,
        default=["core", "details", "valuations", "briefings", "linked"],
    )
    args = parser.parse_args()
    os.umask(0o077)
    if args.budget < 1:
        parser.error("budget must be positive")
    if not VAULT.is_mount() or not DATABASE.is_file():
        raise SystemExit("Missing mounted history")
    key = next(
        x.partition("=")[2].strip()
        for x in (VAULT / "config/runtime.cfg").read_text().splitlines()
        if x.startswith("HITHINK_API_KEY=")
    )
    with (
        tempfile.TemporaryDirectory(dir=ROOT) as tmp,
        duckdb.connect(str(DATABASE), config=CONFIG) as db,
    ):
        day = db.execute("select max(trade_date) from bars").fetchone()[0].isoformat()
        a = Archive(
            db,
            Source(tmp, key, interval=0.26),
            args.batch.isoformat(),
            args.budget,
            4 * 1024**3,
        )
        try:
            for name in args.steps:
                print("start", name, a.calls, flush=True)
                STEPS[name](a, day)
                print("finished pass", name, a.calls, dict(a.stats), flush=True)
        except StopBatch as exc:
            print("partial:", exc)
            raise SystemExit(2) from None
        finally:
            print(day, a.calls, dict(a.stats))


if __name__ == "__main__":
    main()
