# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

StockAdvisor is evolving from an A-share short-term recommendation tool into a **personal stock data hub + full-market / sentiment / sector monitoring system** with the ML+LLM recommender as a sub-module (**monitoring/analysis only — does NOT place orders**).

Target C/S architecture (decided 2026-12-09):
- **Remote Server (Domestic 2C2G Cloud VPS)**: Go real-time ingestion & WebSocket/REST gateway + Python post-market ML/LLM worker (`app/`).
- **macOS Client**: Lightweight Tauri v2 desktop app (Streamlit web UI has been retired).
- Detailed phased roadmap: `docs/TODO/00-README.md`.

## Commands

```bash
# Install Python dependencies (post-market ML/LLM worker & legacy FastAPI)
pip install -r requirements.txt

# Run the full post-market pipeline (CLI)
python run_pipeline.py                            # Auto-detect latest trading day
python run_pipeline.py --date 2026-05-14          # Specific date

# Start FastAPI backend (API docs at http://localhost:8000/docs)
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# Start daily scheduler (runs pipeline at 15:45 on weekdays)
python scheduler.py

# Backfill historical data (edit dates list in pull_history.py first)
python pull_history.py

# Run tests (uses separate test DB: data/test_stock_advisor.db)
pytest tests/ -v
pytest tests/test_ml.py                           # Single test file
```

## Architecture

The Python `app/` codebase follows a **layered architecture** with strict separation (the legacy Streamlit UI `streamlit_app.py` has been retired):

```
macOS Desktop Client (Tauri v2, planned)
    │  HTTPS / WSS
    ▼
app/api/          — FastAPI route handlers, Pydantic schema validation
app/services/     — Business logic orchestration (PipelineService runs 8 steps)
app/repository/   — Data access, one repo per DB table
app/models/       — SQLAlchemy ORM models + engine singleton (SQLite default)
    │
    ▼
data/stock_advisor.db   (SQLite)

External dependencies:
  app/external/akshare_client.py   — AKShare market data (limit-up pool, sentiment, breadth)
  app/external/deepseek_client.py  — DeepSeek API (LLM recommendations)
  app/ml/                          — LightGBM training + prediction
```

Key architecture rules:
- **Services call repositories, never touch DB directly**. Repositories wrap a `session_scope()` context manager (`app/repository/__init__.py`).
- **No future information**: all data is fetched post-market on the same day; labels are built from next-day data only when that day has passed.
- Stock codes are always 6-character strings (e.g., `'000001'`).
- Configuration is centralized in `app/config.py`, reading from `.env` — nothing is hardcoded.

## The 8-step pipeline (PipelineService.run_full_pipeline)

1. **Init DB** — create tables if not exist
2. **Fetch & Save** — AKShare pulls limit-up pool, market breadth; writes to `daily_limit_up`, `daily_sentiment`
3. **Feature Engineering** — computes 10 features per stock (board time, seal strength, turnover, gap, etc.) → `stock_features`
4. **Label Building** — checks T+1 limit-up data, labels each row 1/0, backfills up to 180 days → `stock_features.is_next_day_limit_up`
5. **Model Training** — rolling-window LightGBM (data up to trade_date-1, last 20% validation); saves .pkl + importance CSV to `models/`
6. **Prediction** — loads latest model, predicts probability for today's stocks → `model_predictions`
7. **LLM Recommendation** — builds Chinese prompt (market overview + top 20 ML-ranked candidates), calls DeepSeek, parses JSON → `recommendations`
8. **Track T+1** — fetches actual next-day prices for previous recs, computes max/close returns → `track_results`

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
