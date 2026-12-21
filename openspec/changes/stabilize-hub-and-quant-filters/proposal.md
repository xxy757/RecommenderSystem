# 变更提案 · 采集抗断连、千股压测与量化实盘口径收口（XUE-16 / XUE-27 / XUE-18 / XUE-19）

## Why

1. **线上数据源抗断连缺口（XUE-16）**：在 `voice-screen` 云服务器实盘运行中，东方财富 HTTP 接口（`push2.eastmoney.com`）已出现间歇性 `EOF` 导致 `eastmoney_hub` 与 `eastmoney_ticks` 降级，急需接入 Go 原生通达信 TCP（TDX）二进制备源并实现自动 Failover，避免东财限流或断连中断 L3 焦点池五档与分笔采集。
2. **千股级容量与覆盖率未量化（XUE-27）**：历史 241 日回放显示监控池日均 1,004 只、P95 1,551 只、峰值 1,684 只、极端涨幅日约 4,600 只，尚未针对 1,000 / 1,700 / 4,600 三档规模做可复现离线压测与实盘覆盖率监测。
3. **跟踪收益虚高与阈值散落（XUE-18）**：推荐产生于盘后，实盘最早只能在 T+1 开盘买入；当前 `track_results` 仅按 T 日收盘价 `pre_close` 算收益，高估实盘可实现收益且未识别 T+1 一字板买不进；板块涨停阈值仍硬编码在服务层。
4. **候选不可成交与概率失真（XUE-19）**：送入 LLM 前尚未硬剔除全天一字板及封单/流通比过高的标的；LightGBM 因 `scale_pos_weight` 处理不平衡导致原始输出偏离真实概率。

## What Changes

- **XUE-16**：在 `server-go/internal/provider/` 新增纯 Go 通达信 TCP 二进制适配器（测速择优、断线自动切节点、五档与分笔解码）与 `FailoverQuoteProvider` / `FailoverHubProvider`，在 `config.go` 与 `cmd/server/main.go` 接入环境变量切换与自动熔断 Failover。
- **XUE-27**：新增采集覆盖率值模型 `internal/model/capacity.go`、内存统计器 `internal/store/capacity.go`、只读接口 `GET /api/v1/system/coverage` 以及离线三档容量压测工具 `server-go/cmd/capbench`，输出 1,000 / 1,700 / 4,600 规模的时延、内存、CPU、磁盘、归档耗时、每股缺口与覆盖率口径（区分轮询成功、五档覆盖分母与无真值分笔 `unverified_no_ground_truth`）。
- **XUE-18**：将板块涨停阈值表抽离至 `app/config.py`，在 `track_results` 与追踪接口中新增 T+1 开盘买入可实现收益（`open_max_return`、`open_close_return`）及可买入状态（`is_buyable`、`buyability_reason`），同时兼容 SQLite 存量库无损加列迁移。
- **XUE-19**：新增 `app/services/tradability_filter.py` 并在 `LLMService` 中执行硬过滤与可成交性评级；新增 `app/ml/calibrator.py`（Platt / Isotonic 校准，严格在早停段拟合、零留出集泄漏），输出并持久化校准概率与原始排序分。

### 明确不做

- 不改动本机真实生产数据库 `data/stock_advisor.db`、已训练模型 `models/*.pkl` 或 `.env`。
- 不实现 XUE-20（组合回测/对照实验）、XUE-21（L3 盘口高阶特征）或 XUE-29/30（Agent 运行时）。
- 不新增常驻外部服务、消息队列、未授权降级或对生产库的破坏性重建。

## Capabilities

### New Capabilities

- `tdx-failover`：通达信 TCP 二进制备源 Provider 与五档/分笔自动 Failover。
- `capacity-verification`：1,000 / 1,700 / 4,600 千股级离线容量压测与实盘覆盖率只读遥测。
- `track-open-return`：T+1 开盘买入口径可实现收益、一字板不可买判定与统一配置化涨停阈值。
- `tradability-calibration`：候选池可成交性硬过滤、评级与早停段无泄漏概率重校准。

### Modified Capabilities

- 无（不改写既有已归档能力，保持原有 `max_return` / `close_return` / `limit_up_prob` 字段向后兼容）。

## Impact

- Go：`server-go/internal/provider/`、`internal/config/`、`internal/model/capacity.go`、`internal/store/capacity.go`、`internal/engine/collector.go`、`internal/api/router.go`、`cmd/server/main.go`、`cmd/capbench/`。
- Python：`app/config.py`、`app/models/orm.py`、`app/models/database.py`、`app/repository/track_repo.py`、`app/repository/prediction_repo.py`、`app/services/track_service.py`、`app/services/tradability_filter.py`、`app/services/llm_service.py`、`app/ml/calibrator.py`、`app/ml/trainer.py`、`app/ml/predictor.py`、`app/schemas/responses.py`、`app/api/tracking.py`、`app/api/predictions.py`。
- 架构治理：四路并行开发不修改 `tools/architecture/`，集成阶段统一升级架构契约至 `2026-12-21.4`。
- 设计入口：[design.md](design.md)。
