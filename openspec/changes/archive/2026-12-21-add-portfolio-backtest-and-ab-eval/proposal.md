# 变更提案 · 组合级双基准回测与 LLM vs 纯模型 Top-3 对照实验（XUE-20 · v0.4.0）

## Why

1. **缺少实盘口径的组合级回测与双基准对照（F-6）**：当前客户端 `⌘5 AI 选股推荐` 仅在前端用旧 T 日收盘基准 `close_return` 临时拼出单条等权净值曲线，未按实盘可实现的 **T+1 开盘买入 → T+1 收盘卖出（剔除一字涨停买不进标的）** 汇总净值、最大回撤、胜率与盈亏比，也无法与「全买涨停池基准」「沪深 300 基准」同图比较策略是否具备超额 Alpha。
2. **LLM 终审相对纯模型的净贡献从未量化（F-7）**：当前仅追踪 DeepSeek 终审后的 `recommendations`，未同步记录同日「纯模型 Top-3」的 T+1 可买表现，无法回答“调用 LLM 终审是否比直接按 LightGBM 排序买 Top-3 更有效”。
3. **Go 读取层尚未透出 F-2 可买收益字段**：`server-go/internal/store/sqlite.go` 读取 `track_results` 时仍未读取 v0.3.0 新增的 `open_max_return`、`open_close_return`、`is_buyable`、`buyability_reason` 列，也缺少组合回测与 A/B 对照的只读查询端点。

## What Changes

- **Python 回测与 A/B 对照引擎**：
  - 新增 ORM 表 `model_ab_track_results`（记录同日 `model_top3_filtered` 可成交性硬过滤后前 3 名与 `model_top3_raw` 原始前 3 名的 T+1 表现）与 `backtest_daily`（落库各策略与双基准的日级收益、净值与回撤，支持 `cost_bps=0` 无摩擦与 `cost_bps=15` 双边 0.15% 费率）。
  - 新增 `app/repository/backtest_repo.py`（独占 `model_ab_track_results`、`backtest_daily` 写入权）、`app/services/backtest_service.py`（严格按 `track_date == next_session(rec_date)` 零未来函数计算组合指标、双基准与 LLM vs 纯模型 A/B 差异）与 `app/api/backtest.py`（只读查询接口）。
  - 在 `app/external/akshare_client.py` 新增 `fetch_index_daily`（拉取沪深 300 `sh000300` 日线）；在 `app/services/track_service.py` 扩展同日纯模型 Top-3 追踪并在 `track_yesterday` 中增量同步。
- **Go 只读网关与架构门禁**：
  - 扩展 `server-go/internal/model/types.go`（`TrackResultItem` / `TrackSummary` 兼容新增可选 T+1 开盘可买字段）并新增 `server-go/internal/model/backtest.go`。
  - 在 `server-go/internal/store/sqlite.go` 兼容存量库读取 `track_results` 新列；新增 `server-go/internal/store/backtest.go` 与鉴权只读端点 `GET /api/v1/backtest/summary`。
  - 升级架构防漂移门禁至 `2026-12-21.6`（登记 `XUE-20`、两张新表写入权与新增契约）。
- **macOS 客户端推荐工作台升级**：
  - 升级 `client-macos/src/pages/Recommender/index.tsx` 为 4 曲线同图对照（LLM 精选 / 纯模型 Top-3（可买过滤）/ 全买涨停池基准 / 沪深 300 基准）+ 费率切换（`0%` / `0.15%`）+ 最大回撤 / 胜率 / 盈亏比 / LLM 超额贡献对比条 + T+1 开盘可买明细展示。

### 明确不做

- 不覆写、删除或迁移修改 `data/stock_advisor.db` 既有 `track_results` / `recommendations` 历史原始记录，也不改动 `.env` 或已训练 `models/*.pkl`。
- 不修改现有 `track_results` 唯一约束 `(rec_date, track_date, stock_code)` 及既有 API 返回字段语义。
- 不实现自动下单、盘中撮合模拟或 XUE-21/XUE-29 范围功能。

## Capabilities

### New Capabilities

- `portfolio-backtest-and-ab`：基于 T+1 开盘可买口径的组合级净值回测、全买涨停池/沪深 300 双基准对照、LLM 终审 vs 纯模型 Top-3 A/B 评估及客户端四曲线展示。

### Modified Capabilities

- 无（既有 `track-open-return`、`tracking` 与 `recommendation` 行为保持向后兼容）。

## Impact

- Python：`app/models/orm.py`、`app/schemas/responses.py`、`app/external/akshare_client.py`、`app/repository/backtest_repo.py`、`app/services/{track_service.py,backtest_service.py}`、`app/api/{backtest.py,router.py}`。
- Go：`server-go/internal/model/{types.go,backtest.go}`、`server-go/internal/store/{sqlite.go,backtest.go}`、`server-go/internal/api/router.go`。
- Client：`client-macos/src/{types/api.ts,services/api.ts,pages/Recommender/index.tsx}`、`client-macos/scripts/verify_replay_isolation.mjs`。
- Architecture & Docs：`tools/architecture/{manifest.json,contracts.json,dependency_baseline.json}`、`CHANGELOG.md`、`docs/TODO/20-ml-finance.md`。
- 设计入口：[design.md](design.md)。
