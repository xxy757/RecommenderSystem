# 实施任务 · XUE-15 / XUE-26 / XUE-28

## 1. XUE-15 · 单调度收口、股票池缓存与数据复用
- [ ] 1.1 Go 新增 `hub_stock_universe` 持久化表与 `RestoreUniverseCache` / `PersistUniverseCache`，接入 `Scheduler.Run` 启动恢复（<3s）。
- [ ] 1.2 Go `PythonWorker` 传入 `--from-hub`；Python 新增只读 `app/repository/hub_source.py`、`DataService.fetch_and_save(..., from_hub=...)`、`run_pipeline.py --from-hub`（零 AKShare 调用，缺数显式失败）。
- [ ] 1.3 默认关闭 `app/main.py` 内置调度（`ENABLE_EMBEDDED_SCHEDULER=false`）并废弃旧 `scheduler.py`，补齐 Go/Python 单测。

## 2. XUE-26 · 独立指标体系与滚动规则统一
- [ ] 2.1 Go 迁出值规则至 `model/limit_rules.go` 与 `model.UniverseStock`，彻底清除 `store -> provider` 三条旧债依赖。
- [ ] 2.2 实现 Go `internal/indicators` 与 Python `app/indicators`（`market.sentiment.v1`/`v2`、`focus.rolling.v1`、ST 口径、缺失 `null` 与真实零分离、后端阶段划分）。
- [ ] 2.3 Go 落库 `hub_indicator_sentiment_daily` / `hub_indicator_sentiment_1m` 并接入 `Collector` 与配置回退；Python `history_build.py` / `history_verify.py` 接入可配置滚动规则与按日历史情绪回算披露；跨语言黄金样例双端对账通过。

## 3. XUE-28 · 复盘与实时查询隔离
- [ ] 3.1 Go 新增 `model/replay.go`、`store/replay.go`，改造 `api/router.go` 使所有读接口绑定日期/版本/截止日并保证历史与 `readonly=true` 零刷新/写库副作用。
- [ ] 3.2 前端 `HubContext`、`api.ts`、`types/api.ts`、`format.ts` 及四大工作台页面实现实时/复盘状态隔离、`reqSeq` 防迟到覆盖、后端阶段与 `null` 分渲染、历史缺五档明示与切回实时恢复。
- [ ] 3.3 补齐 Go HTTP 隔离单测与真浏览器四类竞态/缺五档集成验证。

## 4. 集成、门禁与同步
- [ ] 4.1 合并三路分支至 `feat/data-foundation`，审查并更新 `tools/architecture` 至 `2026-12-21.3`（删除 3 条已清零 `store -> provider` 例外）。
- [ ] 4.2 全量运行架构门禁、Python pytest、Go `-race` / `go vet`、客户端构建、真浏览器复盘验证与 OpenSpec 校验，回读并更新 Linear 与 `verification.md`。
