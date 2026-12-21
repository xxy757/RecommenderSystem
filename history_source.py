"""Read public HiThink market data into a local directory, resuming completed files."""

import argparse
import json
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import duckdb
import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent / "data/history"
SH = timezone(timedelta(hours=8))
KINDS = ("limit-up", "limit-break", "limit-down")


def midnight(day):
    return int(datetime.fromisoformat(day + "T00:00:00+08:00").timestamp() * 1000)


class Source:
    def __init__(self, root, key, interval=0.22):
        self.root = root
        self.key = key
        self.interval = interval
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.next = 0
        self.local = threading.local()
        root.mkdir(exist_ok=True, parents=True)

    def read(self, path, **params):
        with self.lock:
            time.sleep(max(0, self.next - time.monotonic()))
            if self.stop.is_set():
                return
            self.next = time.monotonic() + self.interval
        if not hasattr(self.local, "session"):
            self.local.session = requests.Session()
        start = time.monotonic()
        try:
            r = self.local.session.get(
                "https://fuyao.aicubes.cn/api/" + path,
                params=params,
                headers={"X-api-key": self.key},
                timeout=35,
            )
            data = r.json()
            code = data.get("code")
            status = r.status_code
        except (requests.RequestException, ValueError) as error:
            status, code, data = 0, type(error).__name__, {}
        record = [path, params, status, code, round(1000 * (time.monotonic() - start))]
        with self.lock:
            with (self.root / "calls.jsonl").open("a") as f:
                print(json.dumps(record), file=f)
            if status == 429 or code == 4001:
                if data.get("message") == "rate_limited":
                    self.interval = min(self.interval * 2, 2)
                    self.next = time.monotonic() + 2
                else:
                    self.stop.set()
                print(
                    "quota",
                    "stopped" if self.stop.is_set() else "slowed",
                    self.interval,
                    flush=True,
                )
            if code == 2001 or code == 2003:
                self.stop.set()
        if status == 200 and code == 0:
            return data["data"]

    def save(self, name, path, **params):
        file = self.root / (name + ".json")
        if file.exists():
            return json.loads(file.read_text())
        data = self.read(path, **params)
        if data is not None:
            tmp = file.with_suffix(".part")
            tmp.write_text(json.dumps(data, ensure_ascii=False))
            tmp.replace(file)
        return data

    def dump(self, name):
        file = self.root / (name + ".parquet")
        if file.exists():
            return
        d = self.read("dump/market-dumps/" + name + "/download-url")
        if not d or not d["presigned_url"].startswith("https://"):
            raise RuntimeError(f"Dump not available: {name}")
        tmp = file.with_suffix(".parquet.part")
        try:
            with requests.get(d["presigned_url"], stream=True, timeout=120) as r:
                r.raise_for_status()
                with tmp.open("wb") as out:
                    shutil.copyfileobj(r.raw, out)
        except requests.RequestException:
            raise RuntimeError(f"Dump download failed: {name}") from None
        if not duckdb.execute(
            "SELECT count(*) FROM read_parquet(?)", [str(tmp)]
        ).fetchone()[0]:
            raise ValueError("Empty dump")
        tmp.replace(file)

    def pool(self, day, kind):
        name = kind + day
        page = 1
        items = []
        while True:
            d = self.save(
                name if page == 1 else f"{name}.{page}",
                "a-share/special-data/" + kind + "-pool",
                date_ms=midnight(day),
                size=200,
                page=page,
            )
            if not d:
                return False
            items.extend(d["item"])
            meta = d["pagination"]
            if page >= meta["pages"]:
                return len(items) == meta["total"]
            page += 1

    def job(self, job):
        if self.stop.is_set():
            return False
        kind, arg = job
        if kind == "sector":
            return (
                self.save(
                    "members-" + arg,
                    "a-share-index/constituents/ths-stock-list",
                    thscode=arg,
                )
                is not None
            )
        if kind == "dragon":
            return (
                self.save(
                    "dragon" + arg, "a-share/special-data/dragon-tiger-list", date=arg
                )
                is not None
            )
        return self.pool(arg, kind)

    def collect(self, jobs):
        with ThreadPoolExecutor(max_workers=3) as workers:
            n = 0
            for i, success in enumerate(workers.map(self.job, jobs), 1):
                n += bool(success)
                if i % 100 == 0 or i == len(jobs):
                    print(i, len(jobs), "complete", n, flush=True)
        if self.stop.is_set():
            raise SystemExit(
                "Stopped on quota or authentication. Complete files retained."
            )


def collect_history(src, end):
    for name in ["daily-k", "daily-k-10d", "adjustment-factors"]:
        src.dump(name)
    src.save("tickers", "meta/tickers/list", asset_type="a-share", limit=10000)
    latest = duckdb.execute(
        "SELECT max(date_ms) FROM read_parquet(?)", [str(src.root / "daily-k.parquet")]
    ).fetchone()[0]
    if midnight(end) > latest:
        raise ValueError("End exceeds latest closing day in local daily-k snapshot")
    calendar = src.save("calendar", "a-share/calendar/trading-days")
    days = sorted(
        {
            date.fromisoformat(r["date"]).isoformat()
            for r in calendar["item"]
            if r["date"] <= end.replace("-", "")
        },
        reverse=True,
    )
    # Pools may cover additional trading days before the calendar endpoint's first day.
    earlier = duckdb.execute(
        """
        SELECT DISTINCT (epoch_ms(date_ms::BIGINT)+INTERVAL 8 HOUR)::date AS d
        FROM read_parquet(?) WHERE date_ms<? AND date_ms>=? ORDER BY d DESC
    """,
        [
            str(src.root / "daily-k.parquet"),
            midnight(days[-1]),
            midnight(end) - 3 * 366 * 86400000,
        ],
    ).fetchall()
    for (day,) in earlier:
        results = [src.pool(day.isoformat(), kind) for kind in KINDS]
        if not any(results):
            break
    jobs = [(kind, day) for day in days for kind in KINDS[:2]]
    jobs += [("limit-down", day) for day in days]
    jobs += [("dragon", day) for day in days]
    for tag in ["industry", "cn_concept"]:
        data = src.save(tag, "a-share-index/catalog/ths-index-list", tag=tag)
        jobs.extend(("sector", item["thscode"]) for item in data["item"])
    src.collect(list(dict.fromkeys(jobs)))


if __name__ == "__main__":
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument("--interval", type=float, default=0.22)
    args = parser.parse_args()
    collect_history(
        Source(ROOT, os.environ["HITHINK_API_KEY"], args.interval), args.end.isoformat()
    )
