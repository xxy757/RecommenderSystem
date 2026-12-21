# 实施与验证任务 · XUE-20（v0.4.0）

## 1. Python 回测与 A/B 对照引擎（F-6 / F-7）
- [x] 1.1 在 `app/models/orm.py` 新增 `ModelABTrackResult`（`model_ab_track_results`）与 `BacktestDaily`（`backtest_daily`）ORM 模型，并在 `app/schemas/responses.py` 新增回测响应模型。
- [x] 1.2 新增 `app/repository/backtest_repo.py` 独占两张新表写入权，并提供只读日线/推荐/预测/涨停池/回测查询方法。
- [x] 1.3 在 `app/external/akshare_client.py` 新增 `fetch_index_daily` 拉取沪深 300（`sh000300`）日线与涨跌幅（新浪主源 + 腾讯/东财备源）。
- [x] 1.4 新增 `app/services/backtest_service.py` 实现 T+1 可买净值回测、全买涨停池 & 沪深 300 双基准、纯模型 Top-3（可买过滤 + 原始参考）A/B 追踪与差异评估，并在 `app/services/track_service.py` 接入盘后增量同步。
- [x] 1.5 新增 `app/api/backtest.py` 并注册至 `app/api/router.py`（严格仅经 `BacktestService` 读取，零 `G1-PY-API` 违规）。
- [x] 1.6 编写 `tests/test_backtest.py` 覆盖 B1–B3 全部场景并运行全量 `pytest`（238 passed）。

## 2. Go 只读网关与 TrackSummary 兼容升级
- [x] 2.1 在 `server-go/internal/model/types.go` 兼容补齐 `TrackResultItem`/`TrackSummary` T+1 可买收益字段，并新增 `server-go/internal/model/backtest.go`。
- [x] 2.2 更新 `server-go/internal/store/sqlite.go:GetTrackingSummary` 兼容新旧列与 SQLAlchemy `DATE` 列读取，新增 `server-go/internal/store/backtest.go:GetBacktestSummary`。
- [x] 2.3 在 `server-go/internal/api/router.go` 注册鉴权只读端点 `GET /api/v1/backtest/summary`，并编写 Go 单测与 `-race` 验证（B4）。

## 3. macOS 客户端 `⌘5 AI 选股推荐` 图表与明细升级
- [x] 3.1 更新 `client-macos/src/types/api.ts` 与 `client-macos/src/services/api.ts` 接入 `BacktestSummary` 与 `getBacktestSummary`。
- [x] 3.2 升级 `client-macos/src/pages/Recommender/index.tsx` 为四曲线净值对照图、费率切换、KPI/A/B 对比条及 T+1 开盘可买明细列。
- [x] 3.3 扩展 `client-macos/scripts/verify_replay_isolation.mjs` 新增 Recommender 回测四曲线与费率切换真 Chrome CDP 场景（B5，8/8 passed）。

## 4. 架构门禁升级、离线真实数据验收与文档收口
- [x] 4.1 更新 `tools/architecture/manifest.json`（`2026-12-21.6`）与 `contracts.json`，确认 `violation=0, governance=0, unable=0, info=0, debt=16, runtime_ok=True`。
- [x] 4.2 在 `data/stock_advisor.db` 临时副本 + 只读 `data/history/market.duckdb` 上运行真实历史回测与对照报表（B6），完成 Python vs Go 逐项对账并核验原库 SHA-256 不变，记录 `verification.md`。
- [x] 4.3 更新 `CHANGELOG.md`、`docs/TODO/20-ml-finance.md` 与 Linear `XUE-20` / `XUE-22`。
