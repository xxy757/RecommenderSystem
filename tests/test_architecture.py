"""Positive/negative executable samples for the XUE-23 architecture gate."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECK = REPO_ROOT / "tools" / "architecture" / "check.py"
RUNTIME = REPO_ROOT / "tools" / "architecture" / "runtime_guard.py"
MANIFEST_REL = Path("tools/architecture/manifest.json")
SAMPLE_REL = Path("tools/architecture/samples/sentiment_ws_sample.json")
TS_SAMPLE_CHECK = REPO_ROOT / "tools" / "architecture" / "ts_sample_check.mjs"
GO_SAMPLE_TEST = r'''package api

import (
	"encoding/json"
	"fmt"
	"os"
	"testing"

	"github.com/stockadvisor/server-go/internal/model"
)

func TestSharedSentimentEnvelopeSample(t *testing.T) {
	path := os.Getenv("SHARED_SENTIMENT_SAMPLE")
	if path == "" {
		t.Fatal("SHARED_SENTIMENT_SAMPLE not set")
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var env wsEnvelope
	if err := json.Unmarshal(raw, &env); err != nil {
		t.Fatal(err)
	}
	if env.Channel != "sentiment" {
		t.Fatalf("channel field/tag mismatch: got %q", env.Channel)
	}
	if env.Time == "" {
		t.Fatal("time field/tag mismatch: empty")
	}
	if env.Data == nil {
		t.Fatal("data field/tag mismatch: nil")
	}
	dataRaw, err := json.Marshal(env.Data)
	if err != nil {
		t.Fatal(err)
	}
	var pt model.SentimentPoint
	if err := json.Unmarshal(dataRaw, &pt); err != nil {
		t.Fatal(err)
	}
	if pt.BlinkRate < 0 || pt.BlinkRate > 1 {
		t.Fatalf("blink_rate must be ratio 0..1, got %v", pt.BlinkRate)
	}
	if pt.SentimentScore == nil || *pt.SentimentScore < 0 || *pt.SentimentScore > 100 {
		t.Fatalf("sentiment_score must be 0..100, got %v", pt.SentimentScore)
	}
	if pt.TotalAmountYi <= 0 {
		t.Fatalf("total_amount_yi amount must be positive, got %v", pt.TotalAmountYi)
	}
	if pt.TradeDate == "" || pt.TimeLabel == "" {
		t.Fatal("sentiment point trade_date/time_label missing")
	}
	out, err := json.Marshal(wsEnvelope{Channel: env.Channel, Time: env.Time, Data: pt})
	if err != nil {
		t.Fatal(err)
	}
	fmt.Printf("SHARED_SENTIMENT_ENVELOPE=%s\n", out)
}
'''


def run_go_sample(root: Path):
    test_file = root / "server-go" / "internal" / "api" / "shared_sample_test.go"
    test_file.write_text(GO_SAMPLE_TEST, encoding="utf-8")
    env = os.environ.copy()
    env["SHARED_SENTIMENT_SAMPLE"] = str(root / SAMPLE_REL)
    proc = subprocess.run(
        ["go", "test", "./internal/api", "-run", "TestSharedSentimentEnvelopeSample", "-v"],
        cwd=str(root / "server-go"),
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=180,
    )
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith("SHARED_SENTIMENT_ENVELOPE="):
            payload = json.loads(line.split("=", 1)[1])
    return proc, payload


def run_ts_sample(root: Path, sample_payload):
    tmp = root / "client-macos" / "src" / "__sample_payload.json"
    tmp.write_text(json.dumps(sample_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        proc = subprocess.run(
            ["node", str(TS_SAMPLE_CHECK), str(root / "client-macos"), str(tmp)],
            cwd=str(root),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=120,
        )
        return proc.returncode, proc.stdout, proc.stderr
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def _copy_fixture(dst: Path) -> Path:
    root = dst / "repo"
    root.mkdir(parents=True)
    shutil.copytree(REPO_ROOT / "app", root / "app", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "data"))
    shutil.copytree(REPO_ROOT / "server-go", root / "server-go", ignore=shutil.ignore_patterns("data", "bin"))
    shutil.copytree(REPO_ROOT / "client-macos" / "src", root / "client-macos" / "src")
    for name in ("package.json", "package-lock.json", "tsconfig.json"):
        src = REPO_ROOT / "client-macos" / name
        if src.exists():
            shutil.copy2(src, root / "client-macos" / name)
    os.symlink(REPO_ROOT / "client-macos" / "node_modules", root / "client-macos" / "node_modules")
    for p in REPO_ROOT.glob("*.py"):
        shutil.copy2(p, root / p.name)
    spec_rel = Path("openspec/changes/enforce-boundaries-audit-labels/specs/architecture-checks/spec.md")
    (root / spec_rel).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / spec_rel, root / spec_rel)
    tools_dst = root / "tools" / "architecture"
    tools_dst.mkdir(parents=True, exist_ok=True)
    for name in ("manifest.json", "contracts.json", "dependency_baseline.json"):
        shutil.copy2(REPO_ROOT / "tools" / "architecture" / name, tools_dst / name)
    shutil.copytree(REPO_ROOT / "tools" / "architecture" / "samples", tools_dst / "samples")
    return root


@pytest.fixture(scope="session")
def fixture_template(tmp_path_factory):
    return _copy_fixture(tmp_path_factory.mktemp("arch-template"))


@pytest.fixture
def repo_copy(fixture_template, tmp_path):
    dst = tmp_path / "repo"
    shutil.copytree(fixture_template, dst, symlinks=True)
    return dst


def run_check(root: Path, *extra: str, runtime: bool = False):
    cmd = [
        sys.executable,
        str(CHECK),
        "--root",
        str(root),
        "--manifest",
        str(root / MANIFEST_REL),
        "--json",
    ]
    if not runtime:
        cmd.append("--no-runtime")
    cmd.extend(extra)
    proc = subprocess.run(cmd, cwd=str(root), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
    try:
        report = json.loads(proc.stdout)
    except Exception as exc:  # pragma: no cover
        raise AssertionError(f"check output not JSON rc={proc.returncode}: {exc}\nSTDOUT={proc.stdout[-1500:]}\nSTDERR={proc.stderr[-1500:]}") from None
    return proc.returncode, report


def messages(report):
    return "\n".join(d["message"] for d in report["diagnostics"] if d["severity"] == "violation")


def test_positive_baseline_and_runtime_probe(repo_copy):
    rc, report = run_check(repo_copy, runtime=True)
    assert rc == 0, messages(report)
    assert report["counts"]["violation"] == 0
    assert report["counts"]["unable"] == 0
    assert report["counts"]["governance"] == 0
    assert report["counts"]["debt"] > 0
    rt = report["runtime"]
    assert rt["ok"] is True
    assert rt["allowed_write"] is True
    assert rt["denied_unowned"] is True
    assert rt["denied_wrong_table"] is True
    assert rt["denied_readonly"] is True
    assert rt["temp_dir_removed"] is True
    assert str(repo_copy) not in rt["temp_db"]
    assert not (repo_copy / "data" / "stock_advisor.db").exists()


def test_python_indicator_importing_repository_fails(repo_copy):
    d = repo_copy / "app" / "indicators"
    d.mkdir(parents=True, exist_ok=True)
    if not (d / "__init__.py").exists():
        (d / "__init__.py").write_text("", encoding="utf-8")
    (d / "demo.py").write_text("from app.repository.sentiment_repo import SentimentRepository\n", encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 2
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["rule"] == "G1-PY-INDICATORS"]
    assert hits, messages(report)
    assert any("app.indicators.demo" in " -> ".join(h["path"]) and "app.repository.sentiment_repo" in " -> ".join(h["path"]) for h in hits)
    assert any(h["file"] == "app/indicators/demo.py" for h in hits)


def test_python_indicator_shared_schema_is_legal(repo_copy):
    d = repo_copy / "app" / "indicators"
    d.mkdir(parents=True, exist_ok=True)
    if not (d / "__init__.py").exists():
        (d / "__init__.py").write_text("", encoding="utf-8")
    (d / "pure.py").write_text("from app.schemas.responses import RecommendationOut\n\ndef score(x: int) -> int:\n    return x\n", encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 0, messages(report)


def test_go_indicator_importing_store_fails(repo_copy):
    d = repo_copy / "server-go" / "internal" / "indicators"
    d.mkdir(parents=True, exist_ok=True)
    (d / "calc.go").write_text(
        'package indicators\n\nimport "github.com/stockadvisor/server-go/internal/store"\n\nvar _ = store.OpenSQLite\n',
        encoding="utf-8",
    )
    rc, report = run_check(repo_copy)
    assert rc == 2
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["rule"] == "G1-GO-INDICATORS"]
    assert hits, messages(report)
    assert any("github.com/stockadvisor/server-go/internal/store" in " -> ".join(h["path"]) for h in hits)
    assert any(h["file"].endswith("internal/indicators/calc.go") for h in hits)


def test_go_indicator_model_value_is_legal(repo_copy):
    d = repo_copy / "server-go" / "internal" / "indicators"
    d.mkdir(parents=True, exist_ok=True)
    (d / "calc.go").write_text(
        'package indicators\n\nimport "github.com/stockadvisor/server-go/internal/model"\n\nfunc ZeroCount(q model.StockQuote) float64 { return q.Price }\n',
        encoding="utf-8",
    )
    rc, report = run_check(repo_copy)
    assert rc == 0, messages(report)


def test_service_direct_table_write_fails(repo_copy):
    f = repo_copy / "app" / "services" / "rogue_service.py"
    f.write_text(
        'from sqlalchemy import text\n\n'
        'def bad_write(session):\n'
        '    session.execute(text("INSERT INTO daily_sentiment (trade_date) VALUES (\'2026-12-21\')"))\n',
        encoding="utf-8",
    )
    rc, report = run_check(repo_copy)
    assert rc == 2
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["code"] == "G2-TABLE-WRITE"]
    assert any("daily_sentiment" in d["message"] and "app.services.rogue_service:bad_write" in d["symbol"] for d in hits), messages(report)
    assert any(d["file"] == "app/services/rogue_service.py" and d["line"] > 0 for d in hits)


def test_unauthorized_file_write_fails(repo_copy):
    f = repo_copy / "app" / "services" / "rogue_file.py"
    f.write_text('def bad_file():\n    with open("data/x", "w") as f:\n        f.write("x")\n', encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 2
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["code"] == "G2-FILE-WRITE"]
    assert any(d["symbol"] == "app.services.rogue_file:bad_file" and d["file"] == "app/services/rogue_file.py" for d in hits), messages(report)


def test_old_exception_does_not_exempt_new_go_edge(repo_copy):
    f = repo_copy / "server-go" / "internal" / "store" / "bad_extra.go"
    f.write_text(
        'package store\n\nimport _ "github.com/stockadvisor/server-go/internal/provider"\n',
        encoding="utf-8",
    )
    rc, report = run_check(repo_copy)
    assert rc == 2
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["rule"] == "G1-GO-STORE"]
    assert any(h["file"].endswith("internal/store/bad_extra.go") for h in hits), messages(report)


def test_ts_contract_field_removal_fails(repo_copy):
    f = repo_copy / "client-macos" / "src" / "types" / "api.ts"
    text = f.read_text(encoding="utf-8")
    assert "sentiment_score: number | null;" in text
    f.write_text(re.sub(r"^\s*sentiment_score: number \| null;.*\n", "", text, flags=re.M), encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 2
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["code"] == "G3-CONTRACT-FIELD-REMOVED"]
    assert any("ts.MarketOverview" in d["symbol"] and "sentiment_score" in d["message"] for d in hits), messages(report)
    assert any("ts.SentimentPoint" in d["symbol"] for d in hits)


def test_go_contract_json_tag_change_and_new_required_field_fail(repo_copy):
    f = repo_copy / "server-go" / "internal" / "model" / "types.go"
    text = f.read_text(encoding="utf-8")
    text = text.replace('json:"pct_change"', 'json:"pct_renamed"', 1)
    text = text.replace("type MarketOverview struct {\n", 'type MarketOverview struct {\n\tNewRequired string `json:"new_required"`\n', 1)
    f.write_text(text, encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 2
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["code"].startswith("G3-CONTRACT-")]
    assert any(d["code"] == "G3-CONTRACT-FIELD-CHANGED" and "pct_change" in d["message"] for d in hits), messages(report)
    assert any(d["code"] == "G3-CONTRACT-REQUIRED-ADDED" and "NewRequired" in d["message"] for d in hits), messages(report)


def test_go_contract_optional_additive_field_is_legal(repo_copy):
    f = repo_copy / "server-go" / "internal" / "model" / "types.go"
    text = f.read_text(encoding="utf-8")
    text = text.replace("type MarketOverview struct {\n", 'type MarketOverview struct {\n\tNewOptional string `json:"new_optional,omitempty"`\n', 1)
    f.write_text(text, encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 0, messages(report)


def test_wildcard_exception_rejected_by_governance(repo_copy):
    mp = repo_copy / MANIFEST_REL
    manifest = json.loads(mp.read_text(encoding="utf-8"))
    # The old history_build:sync exception has been retired. Inject a fresh wildcard.
    manifest["table_exceptions"].append({
        "analyzer": "python", "table": "hub_daily_bars", "symbol": "history_build:*",
        "ticket": "XUE-25", "exit": "negative test",
    })
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 4
    assert any(d["severity"] == "governance" and d["code"] == "G6-EXCEPTION" and "wildcard" in d["message"] for d in report["diagnostics"])



def test_ts_types_static_import_services_fails(repo_copy):
    f = repo_copy / "client-macos" / "src" / "types" / "probe.ts"
    f.write_text('import "../services/api";\n', encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 2
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["rule"] == "G1-TS-TYPES"]
    assert any("client-macos/src/types/probe.ts" in " -> ".join(h["path"]) and "client-macos/src/services/api.ts" in " -> ".join(h["path"]) for h in hits), messages(report)


def test_ts_types_dynamic_import_services_fails(repo_copy):
    f = repo_copy / "client-macos" / "src" / "types" / "probe.ts"
    f.write_text('export const run = () => import("../services/api");\n', encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 2
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["rule"] == "G1-TS-TYPES"]
    assert any("client-macos/src/types/probe.ts" in " -> ".join(h["path"]) and "client-macos/src/services/api.ts" in " -> ".join(h["path"]) for h in hits), messages(report)


def test_python_new_utils_module_importing_models_fails(repo_copy):
    f = repo_copy / "app" / "utils" / "check.py"
    f.write_text("from app.models.orm import DailyLimitUp\n", encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 2
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["rule"] == "G1-PY-UTILS"]
    assert any("app.utils.check" in " -> ".join(h["path"]) and "app.models.orm" in " -> ".join(h["path"]) for h in hits), messages(report)
    assert any(h["file"] == "app/utils/check.py" for h in hits)


def test_go_file_without_imports_is_legal(repo_copy):
    f = repo_copy / "server-go" / "internal" / "engine" / "product.go"
    f.write_text("package engine\n\nfunc Pure() int { return 1 }\n", encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 0, messages(report)


def test_go_string_sql_write_without_imports_is_table_violation(repo_copy):
    f = repo_copy / "server-go" / "internal" / "engine" / "fake.go"
    f.write_text(
        'package engine\n\n'
        'func Fake(d interface{ Exec(string) }) { d.Exec("DELETE FROM hub_daily_bars") }\n',
        encoding="utf-8",
    )
    rc, report = run_check(repo_copy)
    assert rc == 2, messages(report)
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["code"] == "G2-TABLE-WRITE"]
    assert any("hub_daily_bars" in d["message"] and d["symbol"].endswith("/internal/engine:Fake") for d in hits), messages(report)


def test_python_session_add_constructed_model_resolves_to_table_write(repo_copy):
    f = repo_copy / "app" / "services" / "rogue_add.py"
    f.write_text(
        'from app.models.orm import DailySentiment\n\n'
        'def bad_add(session):\n'
        '    session.add(DailySentiment(trade_date="2026-12-21"))\n',
        encoding="utf-8",
    )
    rc, report = run_check(repo_copy)
    assert rc == 2, messages(report)
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["code"] == "G2-TABLE-WRITE"]
    assert any("daily_sentiment" in d["message"] and d["symbol"] == "app.services.rogue_add:bad_add" for d in hits), messages(report)


def test_shared_sentiment_sample_go_ws_and_ts_contracts_align(repo_copy):
    proc, payload = run_go_sample(repo_copy)
    assert proc.returncode == 0, proc.stdout
    canonical = json.loads((repo_copy / SAMPLE_REL).read_text(encoding="utf-8"))
    assert payload == canonical
    assert 0 <= payload["data"]["blink_rate"] <= 1
    assert payload["data"]["blink_rate"] == 0.2
    assert 0 <= payload["data"]["sentiment_score"] <= 100
    assert payload["data"]["total_amount_yi"] == 12345.67
    rc, out, err = run_ts_sample(repo_copy, payload)
    assert rc == 0, out + err
    parsed = json.loads(out.strip().splitlines()[-1])
    assert parsed["ok"] is True


def test_shared_sentiment_channel_rename_in_go_fails_sample(repo_copy):
    ws_go = repo_copy / "server-go" / "internal" / "api" / "ws.go"
    text = ws_go.read_text(encoding="utf-8")
    assert 'Channel string `json:"channel"`' in text
    ws_go.write_text(text.replace('Channel string `json:"channel"`', 'Channel string `json:"chan"`', 1), encoding="utf-8")
    proc, payload = run_go_sample(repo_copy)
    assert proc.returncode != 0
    assert payload is None
    assert "channel" in proc.stdout.lower()


def test_shared_sentiment_channel_rename_in_ts_contract_fails_sample(repo_copy):
    proc, payload = run_go_sample(repo_copy)
    assert proc.returncode == 0 and payload is not None, proc.stdout
    api_ts = repo_copy / "client-macos" / "src" / "types" / "api.ts"
    text = api_ts.read_text(encoding="utf-8")
    marker = "export interface WSEnvelope<T = unknown> {\n  channel: string;"
    assert marker in text
    api_ts.write_text(text.replace(marker, "export interface WSEnvelope<T = unknown> {\n  chan: string;", 1), encoding="utf-8")
    rc, out, err = run_ts_sample(repo_copy, payload)
    assert rc != 0
    combined = (out + err).lower()
    assert "channel" in combined or "chan" in combined


def test_shared_sentiment_scaled_ratio_and_score_fail_bounds(repo_copy):
    sample_path = repo_copy / SAMPLE_REL
    original = json.loads(sample_path.read_text(encoding="utf-8"))
    for field, bad_value, expect in (("blink_rate", 25.0, "blink_rate"), ("sentiment_score", 101, "sentiment_score")):
        bad = json.loads(json.dumps(original))
        bad["data"][field] = bad_value
        sample_path.write_text(json.dumps(bad, ensure_ascii=False, indent=2), encoding="utf-8")
        proc, payload = run_go_sample(repo_copy)
        assert proc.returncode != 0
        assert payload is None
        assert expect in proc.stdout
        # The architecture gate itself also rejects out-of-unit sample values.
        rc, report = run_check(repo_copy)
        assert rc == 2
        assert any(d["severity"] == "violation" and d["code"] == "G3-SAMPLE-UNIT" and expect in d["message"] for d in report["diagnostics"])

def test_runtime_guard_cli_denies_and_cleans_temp_db(repo_copy):
    proc = subprocess.run(
        [sys.executable, str(RUNTIME), "--check", str(repo_copy), str(repo_copy / MANIFEST_REL)],
        cwd=str(repo_copy),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["ok"] is True
    assert result["allowed_write"] is True
    assert result["denied_unowned"] is True
    assert result["denied_wrong_table"] is True
    assert result["denied_readonly"] is True
    assert result["temp_dir_removed"] is True
    assert not (repo_copy / "data" / "stock_advisor.db").exists()


def test_published_table_access_is_granted_to_exact_writer_only(repo_copy):
    source = repo_copy / "history_build.py"
    with source.open("a", encoding="utf-8") as fh:
        fh.write("\ndef bypass(conn):\n    conn.execute('DELETE FROM hub_current')\n")
    rc, report = run_check(repo_copy)
    assert rc == 2
    assert any(item["code"] == "G2-TABLE-WRITE" and item["symbol"] == "history_build:bypass"
               for item in report["diagnostics"]), messages(report)


def test_pure_calendar_must_not_import_orm(repo_copy):
    calendar = repo_copy / "app" / "utils" / "market_calendar.py"
    with calendar.open("a", encoding="utf-8") as fh:
        fh.write("\nfrom app.models.orm import DailyLimitUp\n")
    rc, report = run_check(repo_copy)
    assert rc == 2
    assert any(item["rule"] == "G1-PY-CALENDAR" for item in report["diagnostics"])


def test_stock_quote_unknown_flow_cannot_silently_become_required(repo_copy):
    path = repo_copy / "client-macos" / "src" / "types" / "api.ts"
    old = path.read_text(encoding="utf-8")
    assert "main_net_inflow: number | null" in old
    path.write_text(old.replace("main_net_inflow: number | null", "main_net_inflow: number"), encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 2
    assert any(item["code"] == "G3-CONTRACT-FIELD-CHANGED" and item["symbol"] == "ts.StockQuote"
               for item in report["diagnostics"]), messages(report)


def test_retired_store_provider_exception_is_permanently_blocked(repo_copy):
    hot_go = repo_copy / "server-go" / "internal" / "store" / "hot.go"
    old = hot_go.read_text(encoding="utf-8")
    hot_go.write_text(
        old.replace(
            '"github.com/stockadvisor/server-go/internal/model"',
            '"github.com/stockadvisor/server-go/internal/model"\n\t_ "github.com/stockadvisor/server-go/internal/provider"',
            1,
        ),
        encoding="utf-8",
    )
    rc, report = run_check(repo_copy)
    assert rc == 2
    hits = [d for d in report["diagnostics"] if d["severity"] == "violation" and d["rule"] == "G1-GO-STORE"]
    assert any(h["file"].endswith("internal/store/hot.go") for h in hits), messages(report)


def test_sentiment_score_nullable_cannot_silently_become_required_number(repo_copy):
    path = repo_copy / "client-macos" / "src" / "types" / "api.ts"
    old = path.read_text(encoding="utf-8")
    assert "sentiment_score: number | null;" in old
    path.write_text(old.replace("sentiment_score: number | null;", "sentiment_score: number;"), encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 2
    assert any(
        item["code"] == "G3-CONTRACT-FIELD-CHANGED" and item["symbol"] == "ts.SentimentPoint"
        for item in report["diagnostics"]
    ), messages(report)


def test_sentiment_v2_formula_mutation_fails_contract_gate(repo_copy):
    sent_go = repo_copy / "server-go" / "internal" / "indicators" / "sentiment.go"
    old = sent_go.read_text(encoding="utf-8")
    assert "0.35*(*components.BreadthScore)" in old
    sent_go.write_text(old.replace("0.35*(*components.BreadthScore)", "0.40*(*components.BreadthScore)", 1), encoding="utf-8")
    rc, report = run_check(repo_copy)
    assert rc == 2
    assert any(
        item["code"] == "G3-CONTRACT-VALUE-CHANGED" and item["symbol"] == "go.formula.market.sentiment.v2"
        for item in report["diagnostics"]
    ), messages(report)
