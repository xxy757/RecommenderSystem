import json
import threading
from types import SimpleNamespace

import duckdb
import pytest

from server_archive import (
    Archive,
    StopBatch,
    cursors,
    departments,
    get_index_batch,
    pages,
)


class Feed:
    def __init__(self, root, handler):
        self.root = root
        self.handler = handler
        self.local = SimpleNamespace()
        self.stop = threading.Event()
        self.calls = []

    def read(self, path, **params):
        self.calls.append((path, params))
        code, values = self.handler(params)
        self.local.result = (429 if code == 4001 else 200, code)
        if code in (2003, 4001, 2001):
            self.stop.set()
        return values


@pytest.fixture
def make(tmp_path):
    with duckdb.connect() as db:
        db.execute("create table source_files(path varchar primary key,payload json)")
        yield lambda handler, limit=10: Archive(
            db, Feed(tmp_path, handler), "test", limit, 0
        )


def test_page_resume_and_duplicate_events(make):
    fetch = lambda p: (
        0,
        {
            "trade_date": "2026-12-25",
            "item": [{"code": "000001"}],
            "pagination": {"page": p["page"], "total": 2, "has_next": p["page"] == 1},
        },
    )
    a = make(fetch, 1)
    with pytest.raises(StopBatch):
        list(pages(a, "events", 1, date="2026-12-25"))
    b = make(fetch)
    assert len(list(pages(b, "events", 1, date="2026-12-25"))) == 2
    assert b.calls == 1
    rows = b.db.execute("select payload from source_files order by path").fetchall()
    assert len(rows) == 2
    assert all(json.loads(r[0])["received"] for r in rows)
    assert not list(pages(b, "events", 1, date="2026-12-24"))
    assert b.stats["events mismatch"] == 1


def test_gap_and_null(make):
    a = make(
        lambda p: (
            0,
            {"item": [None], "pagination": {"page": 1, "total": 5, "has_next": False}},
        )
    )
    assert list(pages(a, "sample", 20)) == [None]
    assert a.stats["sample incomplete"] == 1


def test_auth_quota_and_disk(make):
    a = make(lambda p: (2003, None))
    assert a.get("restricted") is None
    assert a.get("restricted") is None
    assert a.calls == 1 and not a.src.stop.is_set()
    a.src.handler = lambda p: (4001, None)
    with pytest.raises(StopBatch, match="quota"):
        a.get("another")
    assert a.db.execute(
        "select count(*) from source_files where path like 'extra/%'"
    ).fetchone() == (0,)
    a.reserve = 10**24
    with pytest.raises(StopBatch, match="reserve"):
        a.get("over")


def test_bad_index_peer_and_cursor(make):
    a = make(
        lambda p: (
            (1002, None) if ".CSI" in p["thscodes"] else (0, {"item": [p["thscodes"]]})
        )
    )
    get_index_batch(a, "000001.SH,000860.CSI")
    assert a.stats["saved"] == 1
    a.src.handler = lambda p: (0, {"next_ctime": "1.000E9"})
    assert len(list(cursors(a, "news", "ctime", "0", lambda r: r["next_ctime"]))) == 2
    assert a.src.calls[-1][1]["ctime"] == "1.000E9"
    assert a.stats["news repeated cursor"] == 1
    assert list(
        departments({"item": [{"buy_departments": [{"department_id": "T1"}]}]})
    ) == ["T1"]


def test_normalize_missing_suffix(make):
    from server_archive import last_report, listed_codes

    a = make(lambda _: (0, {"item": [{"thscode": "000001.SZ"}]}))
    a.db.execute("create table dragons(trade_date DATE,detail JSON)")
    a.db.execute(
        "insert into dragons values ('2026-12-25',?)",
        [
            json.dumps(
                {
                    "stock_items": [
                        {"ticker": "000001"},
                        {"ticker": "999999"},
                        {"ticker": "600001", "thscode": "600001.SH"},
                    ]
                }
            )
        ],
    )
    assert listed_codes(a, "2026-12-25") == ["000001.SZ", "600001.SH"]
    assert a.stats["unmapped dragon symbol"] == 1
    assert last_report("2026-01-31") == "2025-4"
    assert last_report("2026-12-25") == "2026-3"


def test_not_ready_is_retained_but_refetched(make):
    a = make(lambda _: (0, {"data_status": "not_ready", "item": []}))
    a.get("auction")
    a.src.handler = lambda _: (
        0,
        {"data_status": "final", "item": [{"ticker": "000001"}]},
    )
    assert a.get("auction")["data_status"] == "final"
    assert a.db.execute(
        "select count(*) from source_files where path like 'pending/%'"
    ).fetchone() == (1,)


def test_valuations_cover_each_symbol_once(make):
    from server_archive import valuations

    items = [{"thscode": f"{i:06}.SZ"} for i in range(201)]
    a = make(
        lambda params: (0, {"item": items} if "asset_type" in params else {"item": []})
    )
    valuations(a, "2026-12-25")
    batches = [
        params["thscodes"].split(",")
        for path, params in a.src.calls
        if path.endswith("valuations/snapshot")
    ]
    assert [len(b) for b in batches] == [100, 100, 1]
    assert [s for batch in batches for s in batch] == [v["thscode"] for v in items]


def test_resume_large_request_without_loading_body(make):
    a = make(lambda p: (0, {"item": ["payload"]}))
    a.get("daily", reuse_body=False, thscodes="000001.SZ")
    b = make(lambda p: pytest.fail("duplicate fetch"))
    assert b.get("daily", reuse_body=False, thscodes="000001.SZ") is None
    assert b.get("daily", thscodes="000001.SZ") == {"item": ["payload"]}
    assert b.calls == 0
