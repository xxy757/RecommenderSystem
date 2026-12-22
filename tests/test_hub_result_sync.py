import gzip
import json
import sqlite3
import subprocess
import sys

import pytest

from deploy.sync_results import IMPORT, RESULTS, snapshot


def test_display_only_sync(tmp_path):
    source = tmp_path / "local.db"
    with sqlite3.connect(source) as db:
        for name, columns in RESULTS.items():
            db.execute(f"CREATE TABLE {name} ({','.join(columns.split())},private_note)")
            db.execute(f"INSERT INTO {name} (stock_code,private_note) VALUES ('000001','secret')"
                       if name != 'backtest_daily' else
                       "INSERT INTO backtest_daily (strategy,private_note) VALUES ('llm','secret')")
    data = snapshot(source)
    assert "secret" not in json.dumps(data)
    (tmp_path / "db").mkdir()
    (tmp_path / "backups").mkdir()
    target = tmp_path / "db/state.db"
    db = sqlite3.connect(target)
    db.execute("CREATE TABLE unrelated (id INTEGER)")

    def run():
        return subprocess.run([sys.executable, "-c", IMPORT], cwd=tmp_path,
                              input=gzip.compress(json.dumps(data).encode()), capture_output=True)

    for _ in range(2):
        assert run().returncode == 0
    assert db.execute("SELECT stock_code FROM recommendations").fetchall() == [("000001",)]
    data["recommendations"][1].clear()
    data["backtest_daily"][1].append([])
    assert run().returncode != 0
    assert db.execute("SELECT stock_code FROM recommendations").fetchall() == [("000001",)]
    assert db.execute("SELECT * FROM unrelated").fetchall() == []
    with sqlite3.connect(source) as src:
        src.execute("DELETE FROM recommendations")
    with pytest.raises(ValueError):
        snapshot(source)
