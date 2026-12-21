# 第三批验收 · XUE-15、XUE-26、XUE-28

**结论**：三个 Orca Pi 独立工作区（均验证为 `magpie/opencode-go/deepseek-v4.1-flash`、`high`）交付的单调度与股票池缓存（XUE-15）、纯计算版本化指标与统一滚动规则（XUE-26）、复盘与实时查询隔离（XUE-28）已在主工作区 `master` 分支完成集成与全量验收。原始业务库 `data/stock_advisor.db`、`server-go/data/stock_advisor.db`、42 个 `models/*.pkl` 及 `.env` 校验值全程未改动；未推送远端或上线部署。

[设计](design.md) · [总纲 XUE-22](https://linear.app/xxxue/issue/XUE-22) · [XUE-15](https://linear.app/xxxue/issue/XUE-15) · [XUE-26](https://linear.app/xxxue/issue/XUE-26) · [XUE-28](https://linear.app/xxxue/issue/XUE-28)

## 1. 规格、图节点、实现与测试对应表

| OpenSpec 需求／场景 | 图文件与节点／路径 | 实现文件与符号 | 测试证据与结果 |
|---|---|---|---|
| H1 全市场股票池缓存重启恢复 | `design.md` · `S_CACHE -> S_L1` | `store/universe.go` (`SaveUniverse`/`LoadUniverse`), `engine/collector.go` (`RestoreUniverseCache`/`PersistUniverseCache`), `scheduler/scheduler.go` | ✅ `go test -race` + `test_h1_go_universe_cache_restore_and_persist`：5,400 只缓存 <3s 恢复、0 次上游 `FetchUniverse`、严格保留 `NULL` vs `0` 资金流 |
| H2 `--from-hub` 零 AKShare 复用 | `design.md` · `W_RUN -> W_HUB -> W_PIPE/W_ERR` | `app/repository/hub_source.py` (`load_hub_day_data`), `data_service.py`, `pipeline_service.py`, `run_pipeline.py`, `worker/python_worker.go` | ✅ `test_hub_reuse_and_scheduler.py` + `python_worker_test.go`：完整池、完整空池、缺失显式失败（绝不回落 AKShare）、Go Worker 传 `--from-hub` 及读取 `hub_indicator_sentiment_daily` 均通过 |
| H3 单调度收口 | `design.md` · `W_RUN` | `app/config.py` (`ENABLE_EMBEDDED_SCHEDULER=false`), `app/main.py` (`lifespan`), `scheduler.py` | ✅ FastAPI 默认 `app.state.scheduler is None`；`scheduler.py` 默认抛 `RuntimeError` / CLI 非零退出 |
| I1 独立情绪公式 v1/v2 缺失与真实零 | `design.md` · `I_EVAL -> I_CHK -> I_OK/I_NULL` | `model/limit_rules.go`, `model/indicator.go`, `internal/indicators/sentiment.go`, `app/indicators/sentiment.py`, `store/hot.go` | ✅ 跨语言黄金样本 `tests/fixtures/indicator_golden.json` 双端全通过（全缺失 v1=60/v2=null；真实零 0.0=冰点；0/30/50/70 边界；ST 口径）；`store/` 零 `provider`/`indicators` 导入 |
| I2 版本化情绪存储与切换回退 | `design.md` · `IND_GO -> DB_IND` | `store/indicators.go`, `engine/collector.go`, `config/config.go`, `api/router.go` | ✅ `store/indicators_test.go` + `TestIntegratedIndicatorsStoreAndReplayVersionSwitch`：同日双存 v1/v2，支持默认配置与 `?version=market.sentiment.v1` 回退 |
| I3 滚动规则跨端默认/非默认一致 | `design.md` · `IND_GO`, `IND_PY` | `internal/indicators/rolling.go`, `app/indicators/rolling.py`, `history_build.py`, `history_verify.py` | ✅ 默认（5日20%/10日30%/续期10日）与非默认（5日25%/10日35%/续期7日）含除权日样例 Go/Python 逐条一致 |
| I4 历史按日情绪回算披露 | `design.md` · `IND_PY -> HIST_OUT` | `app/indicators/sentiment.py`, `history_build.py` | ✅ `tests/test_indicators.py` 验证可计算天数/总天数/缺口披露与 `intraday_reconstructible=False` |
| R1 历史与 `readonly=true` 零副作用 | `design.md` · `U_MODE -> U_REP`, `API_REP` | `model/replay.go`, `store/replay.go`, `api/router.go` | ✅ `server-go/internal/api/router_replay_test.go`：总览/行情/情绪窗口/板块成分/焦点列表与详情绑定时点，`readonly=true` 及历史日期下 stub provider/collector 调用 0 次、写库 0 行 |
| R2 前端四类竞态、缺五档与切回实时 | `design.md` · `UI_CTX` | `client-macos/src/context/HubContext.tsx`, `pages/{FocusMonitor,MarketOverview,Sentiment,Sectors}`, `services/api.ts`, `utils/format.ts` | ✅ 真 Chrome CDP (`node client-macos/scripts/verify_replay_isolation.mjs`) 6/6 全过：R2-1 A→B 迟到丢弃、R2-2 实时切历史旧 WS 不覆盖、R2-3 D1→D2 迟到丢弃、R2-4 历史分笔有值+五档缺失明示、R2-5 切回实时 WS 恢复、R2-6 0.0 冰点 vs null 暂无数据 |

## 2. 质量门禁与未决边界

- **架构防漂移门禁（`2026-12-21.3`）**：`exit_code=0`，`violation=0`，`governance=0`，`unable=0`，`info=0`，`runtime=True`；历史债从 **17 条降至 16 条**，永久删除 `store/hot.go`、`store/rolling.go`、`store/sqlite.go` 三条 `store -> provider` 例外并补齐永久拦截反例测试；`go_extract.go` 升级为直接守护 `go.formula.market.sentiment.v1` 与 `go.formula.market.sentiment.v2` 双公式。
- **全量回归**：Python `211 passed`（含架构反例、跨语言黄金样本、中台复用与历史测试）；Go 全部包 `go test -race ./...` 与 `go vet ./...` 通过；客户端 `tsc --noEmit` + `vite build` + Chrome CDP 6/6 通过；OpenSpec 严格校验通过。
- **未验证/后续项**：尚未执行 XUE-27 千股级真实交易日容量压测与 2C2G 线上部署；真实业务库及模型切换需另行决策。

