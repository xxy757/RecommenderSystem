# 实施任务 · XUE-16 / XUE-27 / XUE-18 / XUE-19

## 1. XUE-16 · 通达信 TCP 备源 Provider 与自动 Failover
- [x] 1.1 实现 `server-go/internal/provider/tdx_codec.go` 与 `tdx.go`（现代单帧握手、zlib 解压、五档行情、指数、分笔成交、主机测速择优、断线自动切节点与熔断器）。
- [x] 1.2 实现 `server-go/internal/provider/failover.go`（`FailoverQuoteProvider` / `FailoverHubProvider`，支持 `off`/`auto`/`tdx_only` 与 `DetailHealths` 汇聚）。
- [x] 1.3 更新 `server-go/internal/config/config.go` 与 `cmd/server/main.go` 装配环境变量与 `-tdx-smoke` 探针，补齐本地 TCP Mock Server 全套单测并通过实盘 `-tdx-smoke` 核验。

## 2. XUE-27 · 千股监控池容量压测与覆盖率遥测
- [x] 2.1 新增 `server-go/internal/model/capacity.go` 与内存遥测 `server-go/internal/store/capacity.go`，严格区分轮询成功、五档在池分母覆盖率与无真值分笔状态。
- [x] 2.2 在 `server-go/internal/engine/collector.go` 接入覆盖率采样钩子并泛化 `ProviderHealths()`；在 `internal/api/router.go` 暴露零副作用只读端点 `GET /api/v1/system/coverage`。
- [x] 2.3 实现 `server-go/cmd/capbench` 完成 1,000 / 1,700 / 4,600 三档离线压测与报告输出，补齐单测与临时目录清理。

## 3. XUE-18 · T+1 开盘买入口径与涨停阈值配置化
- [x] 3.1 将板块涨停阈值抽离至 `app/config.py`（支持环境变量覆盖），并在 `app/models/database.py:init_db` 增加通用存量表幂等加列迁移。
- [x] 3.2 更新 `app/models/orm.py:TrackResult`、`app/repository/track_repo.py`、`app/services/track_service.py` 计算并持久化 `low_price`、`open_max_return`、`open_close_return`、`is_buyable`、`buyability_reason`。
- [x] 3.3 更新 `app/schemas/responses.py` 与 `app/api/tracking.py` 返回可实现收益汇总，补齐 `tests/test_tracking.py` 与 `tests/test_config.py`。

## 4. XUE-19 · 可成交性硬过滤与概率重校准
- [x] 4.1 实现 `app/services/tradability_filter.py` 并在 `app/services/llm_service.py` 接入硬过滤、评级标注与防幻觉拦截。
- [x] 4.2 实现 `app/ml/calibrator.py`（Platt/Isotonic 与校准评估指标），集成到 `app/ml/trainer.py`（早停段拟合、holdout 评估、sidecar 持久化）与 `app/ml/predictor.py`。
- [x] 4.3 更新 `app/models/orm.py:ModelPrediction`、`app/repository/prediction_repo.py`、`app/schemas/responses.py:PredictionOut`、`app/api/predictions.py`，新增 `tests/test_tradability_and_calibration.py`。

## 5. 集成、门禁与验证同步
- [x] 5.1 合并四路分支至 `master`，修复实盘 TDX 协议握手/控制字节与容器 UTC 时区问题，审查并升级 `tools/architecture` 契约快照至 `2026-12-21.4`（0 违规、0 未登记契约）。
- [x] 5.2 全量运行 Go `-race`/`go vet`、Python `pytest`、`capbench` 三档离线压测、实盘 `-tdx-smoke` 与 OpenSpec 严格校验，补齐 `verification.md`、`CHANGELOG.md` 并同步 Linear（XUE-16/27/18/19/22）。
