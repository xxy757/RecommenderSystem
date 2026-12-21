"""Runtime write-ownership probe on a temporary SQLite database.

The probe copies the current app modules into a temporary directory, creates a
temporary SQLite database, and installs a SQLite authorizer that derives the
calling module from the live Python stack.  Allowed repository writes pass;
unregistered writers and an owner writing another dataset are denied with a
SQLite authorization error.  No production database, network or secret is used.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterator, List

_WRITE_ACTOR: contextvars.ContextVar[str] = contextvars.ContextVar("architecture_write_actor", default="")


@contextlib.contextmanager
def write_scope(actor_module: str) -> Iterator[None]:
    """Attribute deferred ORM flushes/commits to the writer that opened the scope."""
    token = _WRITE_ACTOR.set(actor_module)
    try:
        yield
    finally:
        _WRITE_ACTOR.reset(token)


def _module_from_path(path: str, root: Path) -> str:
    try:
        rel = Path(path).resolve().relative_to(root.resolve())
    except Exception:
        return ""
    if rel.parts[:1] != ("app",):
        return ""
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _owner_matches(owners: List[str], module: str) -> bool:
    for owner in owners:
        if not owner:
            continue
        if module == owner or module.startswith(owner + "."):
            return True
    return False


def run_probe(root: Path, manifest_path: Path) -> Dict[str, Any]:
    """Execute the probe in a clean child process; return its JSON report."""
    root = root.resolve()
    manifest_path = manifest_path.resolve()
    with tempfile.TemporaryDirectory(prefix="stockadvisor-arch-runtime-") as tmp:
        tmp_root = Path(tmp).resolve()
        # Copy only product Python modules; never copy .env, data or models.
        src_app = root / "app"
        if not src_app.is_dir():
            return {"ok": False, "error": f"missing app directory under {root}"}
        shutil.copytree(
            src_app,
            tmp_root / "app",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "data"),
        )
        env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(tmp_root),
            "PYTHONDONTWRITEBYTECODE": "1",
            "SQLITE_PATH": str(tmp_root / "data" / "runtime_probe.db"),
            "HOME": str(tmp_root),
            "LANG": "C.UTF-8",
        }
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--probe-child",
            str(tmp_root),
            str(manifest_path),
        ]
        proc = subprocess.run(
            cmd,
            cwd=str(tmp_root),
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
        )
        if proc.returncode != 0:
            return {
                "ok": False,
                "error": f"probe child failed rc={proc.returncode}",
                "stderr": proc.stderr.strip()[-1200:],
                "stdout": proc.stdout.strip()[-1200:],
            }
        try:
            report = json.loads(proc.stdout.strip().splitlines()[-1])
        except Exception as exc:
            return {"ok": False, "error": f"invalid probe output: {exc}", "stdout": proc.stdout[-800:]}
        report["temp_dir_removed"] = True
        return report


def _child(tmp_root: Path, manifest_path: Path) -> int:
    sys.path.insert(0, str(tmp_root))
    os.chdir(str(tmp_root))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    table_owners = manifest.get("table_owners", {})
    # Ensure config import creates dirs only under the temp root.
    (tmp_root / "data").mkdir(parents=True, exist_ok=True)
    (tmp_root / "models").mkdir(parents=True, exist_ok=True)

    import app.config as cfg  # noqa: F401
    from app.models import database as dbmod
    from app.repository.sentiment_repo import SentimentRepository
    from sqlalchemy import event, text

    if str(cfg.SQLITE_PATH).startswith(str(tmp_root)) is False:
        print(json.dumps({"ok": False, "error": "SQLITE_PATH escaped temp root"}))
        return 3
    dbmod.init_db()

    allowed_modules: Dict[str, List[str]] = {}
    for table, spec in table_owners.items():
        if "*" in table:
            continue
        allowed_modules[table] = list((spec or {}).get("python", []))
    wildcard_specs = [(t, s) for t, s in table_owners.items() if "*" in t]

    def owners_for(table: str) -> List[str]:
        if table in allowed_modules:
            return allowed_modules[table]
        for pat, spec in wildcard_specs:
            prefix = pat.split("*")[0]
            if table.startswith(prefix):
                return list((spec or {}).get("python", []))
        return []

    def authorizer(action: int, arg1: Any, arg2: Any, dbname: Any, source: Any) -> int:
        if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
            table = str(arg1 or "")
            if table.startswith("sqlite_"):
                return sqlite3.SQLITE_OK
            owners = owners_for(table)
            if not owners:
                return sqlite3.SQLITE_DENY
            scoped = _WRITE_ACTOR.get()
            if scoped:
                return sqlite3.SQLITE_OK if _owner_matches(owners, scoped) else sqlite3.SQLITE_DENY
            frame = sys._getframe(1)
            seen = 0
            while frame is not None and seen < 80:
                module = _module_from_path(frame.f_code.co_filename, tmp_root)
                if module and _owner_matches(owners, module):
                    return sqlite3.SQLITE_OK
                frame = frame.f_back
                seen += 1
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    @event.listens_for(dbmod.engine, "connect")
    def _install(dbapi_connection, connection_record):  # type: ignore[no-untyped-def]
        try:
            dbapi_connection.set_authorizer(authorizer)
        except Exception:
            pass

    dbmod.engine.dispose()

    result: Dict[str, Any] = {
        "ok": False,
        "allowed_write": False,
        "denied_unowned": False,
        "denied_wrong_table": False,
        "denied_readonly": False,
        "temp_db": str(tmp_root / "data" / "runtime_probe.db"),
    }
    from datetime import date

    try:
        # SQLAlchemy flushes at commit time after the repository method returns;
        # bind the deferred flush to the authorized writer module explicitly.
        with write_scope("app.repository.sentiment_repo"):
            sess = dbmod.get_session()
            try:
                SentimentRepository(sess).upsert(date(2026, 12, 21), up_count=10)
                sess.commit()
            finally:
                sess.close()
        with dbmod.engine.connect() as conn:
            value = conn.execute(text("SELECT up_count FROM daily_sentiment LIMIT 1")).scalar_one()
        result["allowed_write"] = value == 10
    except Exception as exc:
        result["allowed_error"] = f"{type(exc).__name__}: {exc}"

    # Unregistered writer (this probe file) attempts a protected table write.
    try:
        with dbmod.engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO recommendations (trade_date, stock_code, stock_name, rank, reason, risk) "
                "VALUES ('2026-12-21','000001','x',1,'x','x')"
            ))
        result["denied_unowned"] = False
    except Exception as exc:
        result["denied_unowned"] = "authorization" in str(exc).lower() or "not authorized" in str(exc).lower()
        result["denied_unowned_error"] = type(exc).__name__

    # A file whose name is an allowed owner module still cannot write another table.
    fake_file = str(tmp_root / "app" / "repository" / "sentiment_repo.py")
    try:
        code = (
            "def bad_write(conn, text):\n"
            "    conn.execute(text(\"INSERT INTO recommendations (trade_date, stock_code, stock_name, rank, reason, risk) VALUES ('2026-12-21','000002','y',1,'x','x')\"))\n"
        )
        ns: Dict[str, Any] = {}
        exec(compile(code, fake_file, "exec"), ns)
        with dbmod.engine.begin() as conn:
            ns["bad_write"](conn, text)
        result["denied_wrong_table"] = False
    except Exception as exc:
        result["denied_wrong_table"] = "authorization" in str(exc).lower() or "not authorized" in str(exc).lower()
        result["denied_wrong_table_error"] = type(exc).__name__

    # Read-only URI connection must also reject writes at the SQLite layer.
    try:
        ro = sqlite3.connect(f"file:{tmp_root / 'data' / 'runtime_probe.db'}?mode=ro", uri=True)
        try:
            ro.execute("INSERT INTO daily_sentiment (trade_date, up_count) VALUES ('2026-12-22', 1)")
            ro.commit()
        finally:
            ro.close()
        result["denied_readonly"] = False
    except Exception as exc:
        result["denied_readonly"] = "readonly" in str(exc).lower() or "read-only" in str(exc).lower()
        result["denied_readonly_error"] = type(exc).__name__

    result["ok"] = bool(result["allowed_write"] and result["denied_unowned"] and result["denied_wrong_table"] and result["denied_readonly"])
    print(json.dumps(result))
    return 0 if result["ok"] else 2


def main() -> int:
    if len(sys.argv) >= 4 and sys.argv[1] == "--probe-child":
        return _child(Path(sys.argv[2]), Path(sys.argv[3]))
    if len(sys.argv) >= 4 and sys.argv[1] == "--check":
        root = Path(sys.argv[2])
        manifest = Path(sys.argv[3])
        print(json.dumps(run_probe(root, manifest)))
        return 0
    print(json.dumps({"ok": False, "error": "usage: runtime_guard.py --check ROOT MANIFEST | --probe-child TMP MANIFEST"}))
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
