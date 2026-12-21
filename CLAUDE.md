# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

StockAdvisor is a **personal stock data hub + full-market / sentiment / sector / focus monitoring & quantitative research platform** with the ML+LLM recommender as a sub-module (**monitoring/analysis only — does NOT place orders**).

Current production topology (Scheme A deployed on `voice-screen` 4C8G Rocky Linux 10):
- **Remote Server (`voice-screen`)**: `garble`-obfuscated static Go hub inside a `FROM scratch` zero-shell Docker container (`svc-hub`), backed by a LUKS2 encrypted data volume (`/mnt/svc-vault` holding `db/state.db`, `backups/`, rotating JSON `logs/hub.log`, and `config/runtime.cfg`), listening strictly on loopback `127.0.0.1:18080` with `HUB_ENABLE_WORKER=false`.
- **Local macOS**: Tauri v2 desktop client (`client-macos/`, connects via `./deploy/tunnel-mac.sh` -> `http://127.0.0.1:8080`) + Python post-market ML/LLM research pipeline (`run_pipeline.py --from-hub` over snapshots synced via `./deploy/sync-to-mac.sh`) + 10-year DuckDB/Parquet history archive (`data/history/`).
- Detailed phased roadmap: `docs/TODO/00-README.md`; deployment ops: `deploy/README.md`; architecture gate: `tools/architecture/manifest.json` (`2026-12-21.3`).

## Commands

```bash
# Architecture drift guard (must stay 0 violations)
.venv/bin/python tools/architecture/check.py --json

# Run Python full test suite (uses temp/test DB — never production DB)
.venv/bin/python -m pytest tests -q

# Run Go race tests & static analysis
(cd server-go && go test -race ./... && go vet ./...)

# Build macOS client & run real Chrome CDP replay-isolation E2E
(cd client-macos && npm run build && node scripts/verify_replay_isolation.mjs)

# Run post-market Python pipeline reusing Go hub tables (zero AKShare calls)
SQLITE_PATH=data/remote-sync/backups/state-YYYY-MM-DD.db \
  .venv/bin/python run_pipeline.py --date YYYY-MM-DD --from-hub

# Remote encrypted server operations (from Mac)
./deploy/vault.sh status          # Vault mount, container stats, zero-leak checks, /health
./deploy/vault.sh logs 100        # Read rotating structured JSON logs inside LUKS vault
./deploy/tunnel-mac.sh            # Open SSH tunnel 127.0.0.1:8080 -> voice-screen:18080
./deploy/sync-to-mac.sh           # Pull WAL-consistent SQLite backup + logs to Mac
./deploy/build-and-deploy.sh      # Local garble cross-compile + remote FROM scratch build
```

> **Single-scheduler rule (XUE-15)**: Go `server-go/internal/scheduler` is the sole scheduler. FastAPI embedded scheduling defaults to OFF (`ENABLE_EMBEDDED_SCHEDULER=false`) and legacy `scheduler.py` is deprecated (refuses to run without `--allow-legacy`).

## Architecture

The repository is a **5-layer modular monolith** (`server-go/` + `app/` + `client-macos/`), enforced by `tools/architecture/check.py` (manifest `2026-12-21.3`):

```
macOS Desktop Client (client-macos/ · Tauri v2 + React 19)
    │  HTTP / WebSocket + Bearer Token (Keychain) via SSH tunnel
    ▼
server-go/        — Go real-time data hub, sole scheduler, pure indicators (v1/v2),
                    versioned snapshots, replay-isolated API, SQLite WAL + daily backup
    │
    ▼  (read-only --from-hub via SQLite ?mode=ro on synced snapshot)
app/indicators/   — Pure Python indicators mirrored with Go via shared golden fixture
app/api/          — FastAPI route handlers (embedded scheduler OFF by default)
app/services/     — Business logic orchestration (PipelineService runs 8 isolated steps)
app/repository/   — Data access (ORM repos + hub_source.py read-only hub reader)
app/models/       — SQLAlchemy ORM models + engine singleton (SQLite default)
app/ml/           — Feature engineering, 70/10/20 temporal LightGBM training, cutoff prediction
app/external/     — DeepSeek LLM client (and legacy AKShare fallback when not --from-hub)
```

Key architecture rules:
- **Enforced by `tools/architecture/check.py` (G1–G6)**: `server-go/internal/store` has zero `provider`/`indicators` imports; pure indicator packages have no network/SQL/clock calls; write ownership is tracked per table and file-writer symbol; historical replay and `readonly=true` requests have zero side effects.
- **Services call repositories, never touch DB directly**. Repositories wrap a `session_scope()` context manager (`app/repository/__init__.py`).
- **No future information**: labels use real exchange calendar (`app/utils/market_calendar.py`) with missing dates kept unknown; LightGBM splits strictly by date boundary (70% train / 10% early-stop / 20% holdout) dropping cross-boundary labels; prediction forbids loading models dated after `trade_date`.
- Stock codes are always 6-character strings (e.g., `'000001'`).
- Configuration is centralized in `app/config.py` / `server-go/internal/config/` — no secrets are hardcoded or committed.

## The 8-step pipeline (`PipelineService.run_full_pipeline`)

1. **Init DB** — create tables if not exist
2. **Fetch & Save** — in `--from-hub` mode, reads Go hub `hub_market_snapshots` / `hub_sentiment_daily` read-only via `app/repository/hub_source.py` (zero AKShare calls; fails explicitly if hub data missing)
3. **Feature Engineering** — computes 10 leak-free features per stock → `stock_features`
4. **Label Building** — checks exact next trading day via `market_calendar.py` (supports `STOCK_LABEL_BATCH` switching, keeps incomplete dates unknown) → `stock_features.is_next_day_limit_up`
5. **Model Training** — 70/10/20 temporal split LightGBM with cross-boundary label purging; saves `models/model_YYYYMMDD.pkl` + importance CSV
6. **Prediction** — selects latest eligible model dated `<= trade_date` → `model_predictions`
7. **LLM Recommendation** — builds Chinese prompt (market overview + top ML candidates), calls DeepSeek, parses JSON → `recommendations`
8. **Track T+1** — calendar-aligned next trading day performance tracking → `track_results`

## Database

Six tables, all use `(trade_date, stock_code)` as composite unique key where applicable:

| Table | Purpose |
|-------|---------|
| `daily_limit_up` | Raw limit-up stock details |
| `daily_sentiment` | Daily market breadth/sentiment (one row per day) |
| `stock_features` | Computed features + T+1 labels |
| `model_predictions` | LightGBM probability scores |
| `recommendations` | LLM final picks with reasoning |
| `track_results` | T+1 actual performance |

`app/models/database.py` provides `init_db()`, `get_session()`, and `upsert()` helper.

## Key configuration (.env)

- `SQLITE_PATH` — default `data/stock_advisor.db`
- `DEEPSEEK_API_KEY`, `DEEPSEEK_BASE_URL`, `DEEPSEEK_MODEL`
- `TRAIN_WINDOW_DAYS=180`, `MIN_TRAIN_SAMPLES=10`, `EARLY_STOPPING_ROUNDS=50`
- `SCHEDULE_TIME=15:45`

## Important conventions (from README)

- Every module has `if __name__ == "__main__":` for standalone testing.
- All network requests and DB operations use explicit try-except with logging.
- All public functions use full type hints and docstrings.
- Tests are in `tests/` with one file per module (`tests/test_xxx.py`), using pytest fixtures from `conftest.py`.
- Tests use a separate DB (`data/test_stock_advisor.db`) — never the production DB.
- **Linear auto-sync workflow**: Project `StockAdvisor 股票监控与数据中台` lives in Linear team `XUE` (workspace `xue`, `c55d3ea1-4744-4dc8-b659-b7ebac387360`). Whenever a sub-section / task item (e.g. `C-x`, `HUB-x`, `OPS-x`, `F-x`, `SEC-x`) is completed and verified, automatically update the corresponding Linear issue status and post a concise completion comment (via `orca linear` / `orca-linear` skill or Linear MCP) and sync the matching checkbox in `docs/TODO/`.
