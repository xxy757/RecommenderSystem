# 验收记录 · XUE-16 / XUE-27 / XUE-18 / XUE-19

> 验收日期：2026-12-21 · 架构门禁版本：`2026-12-21.4` · 目标发布标签：`v0.3.0`

## 一、需求与实现对照表

| OpenSpec 需求／场景 | 图文件与节点／路径 | 实现文件与符号 | 测试证据与结果 |
| --- | --- | --- | --- |
| T1 协议编解码与五档分笔解析 | [design.md](design.md) `Q_TDX` | `server-go/internal/provider/tdx_codec.go`, `tdx.go` | `TestTDXCodecAndMockServerT1` 通过；实盘 `go run ./cmd/server -tdx-smoke` 选定 `110.41.147.114:7709`（39ms），19ms 返回 `000001`/`600519` 真实五档、5 大指数、200 条分笔与 24 笔大单 |
| T2 测速择优与断线自动切换 | [design.md](design.md) `Q_TDX` | `server-go/internal/provider/tdx.go:SelectFastestHost`, `doRequest` | `TestTDXFastestHostAndFailoverT2` 通过（慢节点淘汰、中途 EOF 自动重连切备节点） |
| T3/T4 自动 Failover 与模式控制 | [design.md](design.md) `Q_MODE -> Q_TRY -> Q_TDX` | `server-go/internal/provider/failover.go`, `config/config.go`, `cmd/server/main.go` | `failover_test.go` 全部通过（主源报错/熔断无感切 TDX、`off` 不切、`tdx_only` 直连、双源失败返回组合错误、`DetailHealths` 汇总） |
| C1 三档离线容量压测 | [design.md](design.md) `C_RUN -> C_SIM -> C_REP` | `server-go/cmd/capbench/main.go:runBenchmark`, `runTier` | `cmd/capbench` 单测通过；实跑 `-tiers 1000,1700,4600 -l1-cycles 2 -l3-cycles 3 -ticks-per-stock 10` 全通过（见下表） |
| C2 覆盖率遥测与只读接口 | [design.md](design.md) `Q_COV -> API_COV` | `server-go/internal/model/capacity.go`, `store/capacity.go`, `engine/collector.go`, `api/router.go:handleSystemCoverage` | `store/capacity_test.go`、`api/coverage_test.go` 通过；验证 `tick_completeness_status="unverified_no_ground_truth"`、`quote_target.provisional=true` 及只读 0 副作用 |
| K1 T+1 开盘收益与一字板不可买 | [design.md](design.md) `T_REC -> T_ONE -> T_NO/T_YES` | `app/services/track_service.py:_compute_tracking`, `repository/track_repo.py`, `api/tracking.py` | `tests/test_tracking.py` 通过（高开可买、T+1 一字板不可买且不计入均收益、开板回封可买、缺行情与无效开盘价） |
| K2 涨停阈值配置化与存量库迁移 | [design.md](design.md) `CFG -> TRK_SVC -> TRK_DB` | `app/config.py:LIMIT_UP_THRESHOLDS`, `app/models/database.py:_ensure_sqlite_columns`, `app/models/orm.py:TrackResult` | `tests/test_config.py`、`tests/test_tracking.py` 通过（环境变量覆写生效、旧 SQLite 缺列无损迁移保留历史行） |
| F1 可成交性硬过滤与防幻觉 | [design.md](design.md) `F_FLT -> F_REJ/F_LLM` | `app/services/tradability_filter.py`, `app/services/llm_service.py` | `tests/test_tradability_and_calibration.py` + `tests/test_llm.py` 全绿（OHLC/代理一字板与高封单比硬剔除、高换手秒板保留评级、LLM 幻觉返回被剔除代码拦截） |
| F2 早停段概率重校准与兼容预测 | [design.md](design.md) `M_TR -> M_CAL -> M_HOLD -> F_PRE` | `app/ml/calibrator.py`, `trainer.py`, `predictor.py`, `repository/prediction_repo.py`, `api/predictions.py` | `tests/test_tradability_and_calibration.py` + `tests/test_ml.py` + `tests/test_temporal_ml.py` 全绿（早停段拟合零 holdout 泄漏、Brier 改善与斜率验证、sidecar 持久化与旧 `.pkl` 无 sidecar 回落 `uncalibrated`） |

## 二、XUE-27 离线三档容量压测实测数据

命令：`(cd server-go && go run ./cmd/capbench -tiers 1000,1700,4600 -l1-cycles 2 -l3-cycles 3 -ticks-per-stock 10 -format markdown)`

| 档位 | 全市场 | L1 p50/p95 (ms) | L3 p50/p95 (ms) | 归档耗时 (ms) | HeapAlloc (MB) | HeapSys (MB) | CPU (ms) | SQLite (KB) | Books (KB) | 五档覆盖率 | 分笔完整状态 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1,000 | 5,587 | 17.0 / 48.0 | 4.3 / 4.4 | 151.2 | 5.55 | 62.59 | 291.4 | 6,903.6 | 253.2 | 100.00% | `unverified_no_ground_truth` |
| 1,700 | 5,587 | 15.2 / 28.0 | 6.4 / 6.7 | 220.3 | 6.41 | 70.47 | 348.1 | 8,015.6 | 431.0 | 100.00% | `unverified_no_ground_truth` |
| 4,600 | 5,587 | 17.4 / 39.3 | 16.6 / 17.5 | 479.4 | 10.72 | 70.25 | 731.4 | 12,547.7 | 1,164.8 | 100.00% | `unverified_no_ground_truth` |

## 三、全量门禁与套件核验结果

- **架构防漂移门禁（`2026-12-21.4`）**：`.venv/bin/python tools/architecture/check.py --json` → `exit=0`, `violation=0`, `governance=0`, `unable=0`, `info=0`, `debt=16`, `runtime.ok=True`。
- **Go 全包竞态测试与静态检查**：`(cd server-go && go test -race ./... && go vet ./...)` → 全 10 包通过。
- **Python 全量测试**：`.venv/bin/python -m pytest tests -q` → **235 passed**。
- **OpenSpec 严格校验**：`openspec validate "stabilize-hub-and-quant-filters" --strict --no-interactive` → 通过（Mermaid 图结构已核对，HTML 预览未另行生成）。
- **未完成事项（需真实交易日持续观察）**：`XUE-27` 要求连续 3 个完整交易日实盘验证覆盖率与限流表现，将在 `voice-screen` 升级至 `v0.3.0` 后于实盘交易日持续观测归档。
