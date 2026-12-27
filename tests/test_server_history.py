import json
from datetime import date
import duckdb
import pytest
from server_history import append_days
from history_source import KINDS

DAY = "2026-12-22"


class Fixture:
    def __init__(self, root):
        self.root = root

    def pool(self, day, kind):
        rows = (
            [] if kind != "limit-up" else [{"ticker": "603001", "thscode": "603001.SH"}]
        )
        self.save(
            kind + day,
            "",
            pagination={"total": len(rows), "page": 1, "pages": 1},
            item=rows,
        )
        return True

    def save(self, name, path, **params):
        if name == "ladder":
            params = {"timestamp": 123, "item": [{"date": DAY}]}
        if name.startswith("dragon"):
            params = {"trade_date": DAY}
        (self.root / (name + ".json")).write_text(json.dumps(params))
        return params


def test_close_and_rollback(tmp_path):
    src = Fixture(tmp_path)
    end = date.fromisoformat(DAY)
    with duckdb.connect() as db, duckdb.connect() as recent:
        recent.execute("""CREATE TABLE sessions AS SELECT unnest([DATE '2026-12-21',DATE '2026-12-22']) trade_date;
            CREATE TABLE bars AS SELECT * FROM sessions;
            CREATE TABLE actions(trade_date DATE)""")
        db.execute("""CREATE TABLE bars AS SELECT DATE '2026-12-21' trade_date;
            CREATE TABLE sessions AS SELECT trade_date, 1 n FROM bars;
            CREATE TABLE actions(trade_date DATE);
            CREATE TABLE coverage(day_ DATE,kind VARCHAR,n INT);
            CREATE TABLE pools(day_ DATE,kind VARCHAR,code VARCHAR,detail JSON);
            CREATE TABLE dragons(day_ DATE,detail JSON);
            CREATE TABLE observations(source VARCHAR,ts BIGINT,item JSON);
            CREATE TABLE source_files(path VARCHAR PRIMARY KEY,payload JSON)""")
        src.save("bad", "")
        (tmp_path / "bad.json").write_text("invalid")
        with pytest.raises(duckdb.Error):
            append_days(db, recent, src, end)
        assert db.execute("select count(*) from coverage").fetchone() == (0,)
        (tmp_path / "bad.json").unlink()
        assert append_days(db, recent, src, end) == [DAY]
        assert append_days(db, recent, src, end) == []
        assert db.execute("select count(*),sum(n) from coverage").fetchone() == (
            len(KINDS),
            1,
        )
        assert db.execute("select count(*) from source_files").fetchone() == (5,)


def test_incomplete_pool_aborts_before_commit(tmp_path):
    from server_history import read_day

    class MissingPage(Fixture):
        def pool(self, day, kind):
            self.save(
                kind + day,
                "",
                pagination={"total": 2, "page": 1, "pages": 2},
                item=[{"ticker": "000001"}],
            )
            return True

    with pytest.raises(ValueError, match="pagination"):
        read_day(MissingPage(tmp_path), DAY)


def test_mac_cannot_bootstrap_online_to_local_database(tmp_path):
    from focus_archive import api

    with pytest.raises(ValueError, match="server vault"):
        api("dump/market-dumps/daily-k/download-url", target=tmp_path / "test.db")
