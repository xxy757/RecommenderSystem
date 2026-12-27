from datetime import datetime
from types import SimpleNamespace

import server_insights as svc

DAY = "2026-12-25"
SYMBOL = "000158.SZ"
BID = {
    "thscode": SYMBOL,
    "name": "常山北明",
    "auction_price": 18.2,
    "auction_pct": -1.248,
    "auction_amount": 77054086,
}
EVENT = {
    "thscode": SYMBOL,
    "warn_name": "竞价抢筹",
    "warn_type": "68713",
    "warn_timestamp": int(
        datetime(2026, 12, 25, 9, 25, tzinfo=svc.SH).timestamp() * 1000
    ),
    "bid_change_ratio": -0.01248,
    "bid_amount": 77054086,
}


class Feed:
    def __init__(self, wrong=False):
        self.wrong = wrong

    def get(self, path, **params):
        if path == "meta/tickers/list":
            return {"item": [{"thscode": SYMBOL}]}
        if path.endswith("snapshot"):
            return {
                "timestamp": EVENT["warn_timestamp"],
                "auction_phase": "final",
                "data_status": "ready",
                "item": [] if self.wrong else [BID],
            }
        if path.endswith("opportunities"):
            return {
                "trade_date": DAY,
                "pagination": {"page": 1, "total": 2, "has_next": False},
                "item": [EVENT, EVENT],
            }
        if path.endswith("benchmark"):
            return {"date": DAY, "item": []}
        raise AssertionError(path)


def test_live_to_final_keeps_market_time_and_event_count(tmp_path):
    svc.fetch_auction(Feed(), tmp_path, DAY, [SYMBOL], False)
    v = svc.existing(tmp_path, DAY, "auction")
    assert not v["final"] and len(v["events"]) == 1
    assert v["events"][0]["pct"] == -1.248
    svc.fetch_auction(Feed(True), tmp_path, DAY, [], True)
    assert not svc.existing(tmp_path, DAY, "auction")["final"]
    svc.fetch_auction(Feed(), tmp_path, DAY, [], True)
    svc.auction(tmp_path, DAY, [], [], False)
    v = svc.existing(tmp_path, DAY, "auction")
    assert v["final"] and v["events_complete"] and len(v["events"]) == 2
    assert v["items"][0]["amount"] == 77054086
    assert (tmp_path / "version").read_text().startswith("auction " + DAY)


def test_incomplete_or_cross_date_pages():
    a = {
        "trade_date": DAY,
        "pagination": {"page": 1, "total": 2, "has_next": True},
        "item": [EVENT],
    }
    b = {
        "trade_date": DAY,
        "pagination": {"page": 2, "total": 2, "has_next": False},
        "item": [EVENT],
    }
    assert svc.complete_events(DAY, [a]) is None
    assert svc.complete_events(DAY, [a, b]) == [EVENT, EVENT]
    assert svc.complete_events(DAY, [a, {**b, "trade_date": "2026-12-24"}]) is None


def test_dragons_partial_and_duplicate_periods(tmp_path):
    base = {"thscode": SYMBOL, "name": "常山北明", "range_days": 1, "net_value": 0}
    board = {
        "board_type": "all",
        "trade_date": DAY,
        "count": 3,
        "stock_items": [base, {**base, "range_days": 3}, {"ticker": "200001"}],
    }
    assert not svc.dragon(tmp_path, DAY, {"all": {**board, "trade_date": "2026-12-24"}})
    assert svc.dragon(tmp_path, DAY, {"all": board})
    assert not svc.dragon(tmp_path, DAY, {"all": {**board, "count": 4}})
    assert svc.dragon(
        tmp_path,
        DAY,
        {
            "hot_money": {
                "board_type": "hot_money",
                "trade_date": DAY,
                "hot_money_items": [{"name": "游资甲", "rows": [base]}],
            }
        },
    )
    data = svc.existing(tmp_path, DAY, "dragon")
    assert data["boards"] == ["all", "hot_money"]
    a, b = data["items"]
    assert (
        a["net"] == 0
        and a["org"] is None
        and a["traders"] == ["游资甲"]
        and not b["traders"]
    )


def test_partial_map_does_not_replace(tmp_path):
    row = {
        "thscode": SYMBOL,
        "index_list": [{"type": "industry", "thscode": "123.TI", "name": "测试行业"}],
    }
    svc.sector_view(tmp_path, DAY, [row, row])
    before = svc.existing(tmp_path, DAY, "sectors")
    assert before["items"][0]["codes"] == ["000158"]
    feed = SimpleNamespace(
        get=lambda path, **args: (
            {"item": [row]} if path == "meta/tickers/list" else None
        )
    )
    assert not svc.fetch_map(feed, tmp_path, DAY)
    assert before == svc.existing(tmp_path, DAY, "sectors")


def test_worker_slot_and_lock(tmp_path, monkeypatch):
    import fcntl

    class Friday(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 25, 15, 30, tzinfo=tz)

    calls = []
    monkeypatch.setattr(svc, "datetime", Friday)
    monkeypatch.setattr(svc, "ROOT", tmp_path)
    monkeypatch.setattr(svc, "collect", lambda *xs: calls.append(xs))
    path = tmp_path / "update.lock"
    path.touch()
    job = {"day": DAY, "phase": "close"}
    with path.open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        svc.run_job(tmp_path, job)
    svc.run_job(tmp_path, {"day": DAY, "phase": "live"})
    svc.run_job(tmp_path, {"day": "2026-12-24", "phase": "close"})
    assert calls == []
    svc.run_job(tmp_path, job)
    assert len(calls) == 1 and calls[0][2] == "close"


def test_dragon_buy_sell_seats_rank_type_and_org_guard(tmp_path):
    base1 = {"thscode": SYMBOL, "name": "常山北明", "range_days": 1, "net_value": 1000}
    base3 = {"thscode": SYMBOL, "name": "常山北明", "range_days": 3, "net_value": 3000}
    boards = {
        "all": {
            "board_type": "all",
            "trade_date": DAY,
            "count": 2,
            "stock_items": [base1, base3],
        },
        "hot_money": {
            "board_type": "hot_money",
            "trade_date": DAY,
            "hot_money_items": [
                {
                    "name": "宁波桑田路",
                    "rows": [{**base1, "hot_money_item_net_value": 49176151.0}],
                }
            ],
        },
    }
    seats_ctx = {
        "inst": {
            (DAY, SYMBOL, 1): {
                "range_days": 1,
                "org_buy_value": 20000000,
                "org_sell_value": 5000000,
                "org_net_value": 15000000,
                "org_buy_num": 2,
                "org_sell_num": 1,
                "buy_departments": [
                    {"name": "机构专用", "department_id": "THS59"},
                    {"name": "开源证券股份有限公司西安西大街证券营业部", "department_id": "D1"},
                ],
                "sell_departments": [
                    {"name": "开源证券股份有限公司西安西大街证券营业部", "department_id": "D1"},
                    {"name": "华鑫证券有限责任公司上海分公司", "department_id": "D2"},
                ],
            },
            (DAY, SYMBOL, 3): {
                "range_days": 3,
                "org_buy_value": None,
                "org_sell_value": None,
                "org_net_value": None,
                "org_buy_num": 0,
                "org_sell_num": 0,
                "buy_departments": [
                    {"name": "开源证券股份有限公司西安西大街证券营业部", "department_id": "D1"},
                ],
                "sell_departments": [],
            },
        },
        "dept_net": {
            ("D1", SYMBOL, DAY, 0): 11111.0,
            ("D1", SYMBOL, DAY, 1): 33333.0,
            ("D2", SYMBOL, DAY, 0): -22222.0,
            ("THS59", SYMBOL, DAY, 0): 99999.0,  # MUST NEVER be assigned to single THS59 slot
        },
    }
    assert svc.dragon(tmp_path, DAY, boards, seats_ctx)
    data = svc.existing(tmp_path, DAY, "dragon")
    d1, d3 = data["items"]
    assert d1["seats_ready"] is True
    assert d1["org_buy"] == 20000000 and d1["org_sell"] == 5000000 and d1["org"] == 15000000
    assert d1["trader_details"] == [{"name": "宁波桑田路", "net": 49176151.0}]
    # THS59 must stay net=None; D1 gets rank_type=0 net and both=True (做T)
    assert d1["buy_seats"][0]["id"] == "THS59" and d1["buy_seats"][0]["net"] is None
    assert d1["buy_seats"][1]["id"] == "D1" and d1["buy_seats"][1]["net"] == 11111.0
    assert d1["buy_seats"][1]["both"] is True and d1["buy_seats"][1]["short_name"] == "开源证券西安西大街"
    assert d1["sell_seats"][0]["both"] is True and d1["sell_seats"][1]["net"] == -22222.0
    # 3-day board strictly maps to rank_type=1
    assert d3["buy_seats"][0]["id"] == "D1" and d3["buy_seats"][0]["net"] == 33333.0
    assert d3["buy_seats"][0]["both"] is False


def test_seats_view_no_lookahead_and_hot_money_returns(tmp_path):
    import json as _json
    import duckdb

    db_path = tmp_path / "m.duckdb"
    with duckdb.connect(str(db_path)) as db:
        db.execute("CREATE TABLE sessions(trade_date DATE)")
        db.execute("CREATE TABLE bars(thscode VARCHAR, trade_date DATE, close_price DOUBLE, volume DOUBLE)")
        db.execute("CREATE TABLE actions(thscode VARCHAR, trade_date DATE, new_shares DOUBLE, dividend DOUBLE, payment DOUBLE)")
        db.execute("CREATE TABLE pools(thscode VARCHAR, trade_date DATE, kind VARCHAR)")
        db.execute("CREATE TABLE source_files(path VARCHAR, payload JSON)")
        db.executemany("INSERT INTO sessions VALUES (?)", [("2026-12-23",), ("2026-12-24",), ("2026-12-25",)])
        db.executemany(
            "INSERT INTO bars VALUES (?,?,?,?)",
            [
                (SYMBOL, "2026-12-23", 10.0, 1000),
                (SYMBOL, "2026-12-24", 11.0, 1000),
                (SYMBOL, "2026-12-25", 10.45, 1000),
            ],
        )
        db.execute("INSERT INTO pools VALUES (?,?,?)", (SYMBOL, "2026-12-24", "limit-up"))
        db.executemany(
            "INSERT INTO source_files VALUES (?,?)",
            [
                (
                    "extra/2026-12-26/a-share/special-data/dragon-tiger-stock-institution/a.json",
                    _json.dumps(
                        {
                            "endpoint": "a-share/special-data/dragon-tiger-stock-institution",
                            "received": "2026-12-26T10:00:00+08:00",
                            "data": {
                                "thscode": SYMBOL,
                                "trade_date": "2026-12-24",
                                "item": [
                                    {
                                        "range_days": 1,
                                        "buy_departments": [
                                            {"department_id": "D1", "name": "开源证券股份有限公司西安西大街证券营业部"},
                                            {"department_id": "D2", "name": "华鑫证券有限责任公司上海分公司"},
                                        ],
                                        "sell_departments": [],
                                    }
                                ],
                            },
                        }
                    ),
                ),
                (
                    "extra/2026-12-26/a-share/special-data/dragon-tiger-department-history/d1.json",
                    _json.dumps(
                        {
                            "endpoint": "a-share/special-data/dragon-tiger-department-history",
                            "params": {"department_id": "D1"},
                            "received": "2026-12-26T10:00:01+08:00",
                            "data": {
                                "pagination": {"total": 50},
                                "item": [
                                    {"thscode": SYMBOL, "name": "常山北明", "trade_date": "2026-12-25", "change_ratio": -0.05, "net_buy_amount": 5000000, "rank_type": 0},
                                    {"thscode": SYMBOL, "name": "常山北明", "trade_date": "2026-12-25", "change_ratio": -0.05, "net_buy_amount": 7000000, "rank_type": 1},
                                    {"thscode": SYMBOL, "name": "常山北明", "trade_date": "2026-12-24", "change_ratio": 0.1, "net_buy_amount": 8000000, "rank_type": 0},
                                    {"thscode": SYMBOL, "name": "常山北明", "trade_date": "2026-12-23", "change_ratio": 0.02, "net_buy_amount": 6000000, "rank_type": 0},
                                ],
                            },
                        }
                    ),
                ),
                (
                    "extra/2026-12-26/a-share/special-data/dragon-tiger-department-classic-record/d1.json",
                    _json.dumps(
                        {
                            "endpoint": "a-share/special-data/dragon-tiger-department-classic-record",
                            "params": {"department_id": "D1"},
                            "received": "2026-12-26T10:00:02+08:00",
                            "data": {
                                "department_id": "D1",
                                "classic_record": {"thscode": SYMBOL, "name": "常山北明", "board_pattern": "5天4板"},
                            },
                        }
                    ),
                ),
                (
                    "extra/2026-12-26/a-share/special-data/dragon-tiger-list/hm24.json",
                    _json.dumps(
                        {
                            "endpoint": "a-share/special-data/dragon-tiger-list",
                            "received": "2026-12-26T10:00:03+08:00",
                            "data": {
                                "board_type": "hot_money",
                                "trade_date": "2026-12-24",
                                "hot_money_items": [
                                    {
                                        "name": "章盟主",
                                        "rows": [
                                            {"thscode": SYMBOL, "name": "常山北明", "range_days": 1, "change": 0.1, "hot_money_item_net_value": 12000000}
                                        ],
                                    }
                                ],
                            },
                        }
                    ),
                ),
            ],
        )

    # Open read-only just like production --seed
    with duckdb.connect(str(db_path), read_only=True) as db:
        ctx = svc.load_seat_archives(db)
        ret = svc.load_return_index(db, ctx)

    # Snapshot on 2026-12-24 must NOT include 2026-12-25 op OR 2026-12-25 next-day return!
    assert svc.seats_view(tmp_path, "2026-12-24", ctx, ret)
    s24 = svc.existing(tmp_path, "2026-12-24", "seats")
    by_id24 = {x["id"]: x for x in s24["items"]}
    d1_24 = by_id24["D1"]
    assert all(op["day"] <= "2026-12-24" for op in d1_24["ops"])
    assert d1_24["ops"][0]["day"] == "2026-12-24" and d1_24["ops"][0]["next_pct"] is None
    assert d1_24["ops"][1]["day"] == "2026-12-23" and d1_24["ops"][1]["next_pct"] == 10.0
    assert d1_24["win_rate"] == 100.0 and d1_24["avg_next_pct"] == 10.0
    assert d1_24["classic"]["pattern"] == "5天4板"
    assert d1_24["peers"][0]["id"] == "D2" and d1_24["peers"][0]["count"] == 1
    assert "hm:章盟主" in by_id24 and by_id24["hm:章盟主"]["today_net"] == 12000000

    # Snapshot on 2026-12-25 now knows 2026-12-24 -> 2026-12-25 return (-5.0%)
    # and must NOT double-count 1-day (5M) + 3-day (7M) for the same stock on 12-25!
    assert svc.seats_view(tmp_path, "2026-12-25", ctx, ret)
    s25 = svc.existing(tmp_path, "2026-12-25", "seats")
    by_id25 = {x["id"]: x for x in s25["items"]}
    d1_25 = by_id25["D1"]
    assert d1_25["today_count"] == 1 and d1_25["today_net"] == 5000000
    assert d1_25["ops"][0]["day"] == "2026-12-25" and d1_25["ops"][0]["next_pct"] is None
    assert any(o["day"] == "2026-12-24" and o["next_pct"] == -5.0 for o in d1_25["ops"])
    assert d1_25["win_rate"] == 50.0 and d1_25["avg_next_pct"] == 2.5
    assert by_id25["hm:章盟主"]["ops"][0]["next_pct"] == -5.0


def test_fetch_seat_details_prioritizes_followed_and_republishes(tmp_path):
    import json as _json
    import duckdb

    db_path = tmp_path / "c.duckdb"
    with duckdb.connect(str(db_path)) as db:
        db.execute("CREATE TABLE sessions(trade_date DATE)")
        db.execute("CREATE TABLE bars(thscode VARCHAR, trade_date DATE, close_price DOUBLE, volume DOUBLE)")
        db.execute("CREATE TABLE actions(thscode VARCHAR, trade_date DATE, new_shares DOUBLE, dividend DOUBLE, payment DOUBLE)")
        db.execute("CREATE TABLE pools(thscode VARCHAR, trade_date DATE, kind VARCHAR)")
        db.execute("CREATE TABLE source_files(path VARCHAR, payload JSON)")
        db.execute("INSERT INTO sessions VALUES (?)", (DAY,))
        # Pre-seed classic record for D1 so it should NOT be re-fetched.
        db.execute(
            "INSERT INTO source_files VALUES (?,?)",
            (
                "extra/2026-12-20/a-share/special-data/dragon-tiger-department-classic-record/d1.json",
                _json.dumps(
                    {
                        "endpoint": "a-share/special-data/dragon-tiger-department-classic-record",
                        "params": {"department_id": "D1"},
                        "received": "2026-12-20T18:00:00+08:00",
                        "data": {"department_id": "D1", "classic_record": {"thscode": SYMBOL, "name": "常山北明", "board_pattern": "3天3板"}},
                    }
                ),
            ),
        )
        base = {"thscode": SYMBOL, "name": "常山北明", "range_days": 1, "net_value": 1000}
        boards = {
            "all": {"board_type": "all", "trade_date": DAY, "count": 1, "stock_items": [base]},
            "org": None,
            "hot_money": None,
        }
        assert svc.dragon(tmp_path, DAY, boards)

        calls = []

        class FakeArchive:
            def get(self, path, **params):
                calls.append((path, params))
                if path.endswith("dragon-tiger-stock-institution"):
                    data = {
                        "thscode": params["thscode"],
                        "trade_date": params["date"],
                        "item": [
                            {
                                "range_days": 1,
                                "org_buy_value": None,
                                "org_sell_value": None,
                                "org_net_value": None,
                                "org_buy_num": 0,
                                "org_sell_num": 0,
                                "buy_departments": [
                                    {"department_id": "THS59", "name": "机构专用"},
                                    {"department_id": "D1", "name": "开源证券股份有限公司西安西大街证券营业部"},
                                ],
                                "sell_departments": [],
                            }
                        ],
                    }
                elif path.endswith("dragon-tiger-department-history"):
                    data = {
                        "pagination": {"total": 20},
                        "item": [
                            {
                                "thscode": SYMBOL,
                                "name": "常山北明",
                                "trade_date": DAY,
                                "change_ratio": 0.1,
                                "net_buy_amount": 8888000,
                                "rank_type": 0,
                            }
                        ],
                    }
                elif path.endswith("dragon-tiger-department-classic-record"):
                    data = {
                        "department_id": params["department_id"],
                        "department_name": "自定义关注营业部",
                        "classic_record": {"thscode": None, "name": None, "board_pattern": None},
                    }
                else:
                    raise AssertionError(path)
                db.execute(
                    "INSERT INTO source_files VALUES (?,?)",
                    (
                        f"extra/{DAY}/{path}/{len(calls)}.json",
                        _json.dumps({"endpoint": path, "params": params, "received": "2026-12-25T16:05:00+08:00", "data": data}),
                    ),
                )
                return data

        ok = svc.fetch_seat_details(
            FakeArchive(), db, tmp_path, DAY, boards, followed_seats=["DFOLLOW", "hm:章盟主", "THS59"]
        )
        assert ok is True

    # D1 classic-record already archived -> must NOT re-fetch; DFOLLOW classic-record SHOULD be fetched.
    assert not any(p.endswith("classic-record") and pr["department_id"] == "D1" for p, pr in calls)
    assert any(p.endswith("classic-record") and pr["department_id"] == "DFOLLOW" for p, pr in calls)
    assert any(p.endswith("department-history") and pr["department_id"] == "DFOLLOW" for p, pr in calls)
    assert not any(pr.get("department_id") in ("THS59", "hm:章盟主") for _, pr in calls)

    drag = svc.existing(tmp_path, DAY, "dragon")
    assert drag["items"][0]["seats_ready"] is True
    assert drag["items"][0]["buy_seats"][1]["net"] == 8888000
    seats = svc.existing(tmp_path, DAY, "seats")
    ids = {x["id"] for x in seats["items"]}
    assert "D1" in ids and "DFOLLOW" in ids
