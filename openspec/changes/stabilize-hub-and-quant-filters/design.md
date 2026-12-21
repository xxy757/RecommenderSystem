# D1 · 第四批：TDX 备源、千股容量核验与量化实盘口径收口（XUE-16 / XUE-27 / XUE-18 / XUE-19）

## 设计确认

- **版本与状态**：D1（2026-12-21），已确认推进。
- **确认依据**：依据 Linear 票据 [XUE-16](https://linear.app/xxxue/issue/XUE-16)、[XUE-27](https://linear.app/xxxue/issue/XUE-27)、[XUE-18](https://linear.app/xxxue/issue/XUE-18)、[XUE-19](https://linear.app/xxxue/issue/XUE-19) 及 `docs/TODO/20-ml-finance.md`，并于 2026-12-21 本会话中由用户明确确认按选项 1（稳扎稳打）沿用 Orca + Pi 并行开发推进四项任务。
- **范围约束**：仅实现本次已确定的业务流程、数据流和验收场景。不自行增加未被需求支持的业务分支、状态、自动重试、降级兜底、缓存、兼容层、后台任务或架构抽象。新增这些机制必须有明确需求依据，并先同步到相关图和规格。优先沿用项目结构和现有能力，采用满足验收条件的最小实现。
- **行为规格**：`specs/tdx-failover/spec.md`、`specs/capacity-verification/spec.md`、`specs/track-open-return/spec.md`、`specs/tradability-calibration/spec.md`。

## 1. 业务流程图

```mermaid
flowchart TD
    Q_REQ[Go 中台发起五档/分笔采集] --> Q_MODE{HUB_TDX_MODE}
    Q_MODE -->|tdx_only| Q_TDX[直连 TDX TCP 测速优选节点]
    Q_MODE -->|off| Q_PRI[仅调用主源 腾讯/东财]
    Q_MODE -->|auto| Q_TRY[调用主源 腾讯/东财]
    Q_TRY --> Q_OK{主源成功?}
    Q_OK -->|是| Q_COV[记录覆盖率与时延遥测]
    Q_OK -->|否/熔断| Q_TDX --> Q_COV

    C_RUN[离线三档压测 1000/1700/4600] --> C_SIM[真实 Collector + HotStore + SQLite]
    C_SIM --> C_REP[输出时延/RSS/CPU/磁盘/归档/缺口报告]

    T_REC[T+1 跟踪请求] --> T_DATA{存在同日行情?}
    T_DATA -->|否| T_MISS[is_buyable=null, missing_quote]
    T_DATA -->|是| T_ONE{T+1 一字涨停不可买?}
    T_ONE -->|是| T_NO[is_buyable=0, open_*_return=null]
    T_ONE -->|否| T_YES[is_buyable=1, 计算 open_max/open_close 收益]

    M_TR[滚动三段训练] --> M_CAL[在 early_stop 段拟合 Platt/Isotonic 校准器]
    M_CAL --> M_HOLD[独立 holdout 评估 AUC/Brier/ECE/斜率]
    M_HOLD --> F_PRE[预测输出 calibrated_prob + raw_score]
    F_PRE --> F_FLT{可成交性硬过滤}
    F_FLT -->|全天一字或封单比超阈值| F_REJ[硬剔除 禁止进入 LLM 与推荐]
    F_FLT -->|通过| F_LLM[标注可成交性评级后送入 LLM 终审]
```

| 节点 | 允许条件 | 禁止行为（MUST NOT） | 精确状态/错误 |
|---|---|---|---|
| `Q_MODE` / `Q_TRY` | `auto` 仅在主源返回错误或 `ErrCircuitOpen` 时切换 TDX；TDX 惰性建连 | 启动阶段同步阻塞扫描公网节点导致冷启动超时；吞掉双源均失败的错误 | `off` / `auto` / `tdx_only` / `ErrCircuitOpen` |
| `Q_COV` / `C_REP` | 区分轮询成功、五档在池时段分母覆盖率与无真值分笔状态 | 无独立分笔真值时宣称分笔完整；`GET /api/v1/system/coverage` 产生写库或网络副作用 | `unverified_no_ground_truth` / `target_provisional: true` |
| `T_ONE` | 使用 `app.config.LIMIT_UP_THRESHOLDS` 判断板块涨停阈值，区分一字板不可买与开板可买 | 将一字板不可买记入 `avg_open_*_return`；修改原 `max_return`/`close_return`/`is_hit` 语义 | `buyable` / `t1_one_word_limit_up` / `missing_quote` / `invalid_open_price` |
| `M_CAL` / `M_HOLD` | 保留 `scale_pos_weight`，校准器仅在 `X_early, y_early` 拟合 | 使用 `X_holdout, y_holdout` 拟合或调参校准器；破坏旧 `model_*.pkl` 反序列化 | `platt` / `isotonic` / `uncalibrated` |
| `F_FLT` | 硬剔除全天一字板及 `seal_ratio >= max_seal_ratio`，保留换手板并评级 | 允许已剔除股票因 LLM 幻觉进入最终推荐入库；误杀高换手秒板 | `high` / `medium` / `low` / `untradable` |

## 2. 数据流图

```mermaid
flowchart LR
    UP_EM[东财 / 腾讯主源] -->|StockQuote / FocusTick| FO[provider/failover.go]
    UP_TDX[TDX TCP 节点池] -->|二进制五档/分笔| TDX[provider/tdx.go + tdx_codec.go]
    TDX -->|Failover 备源| FO
    FO -->|行情与分笔| COL[engine/collector.go]
    COL -->|写入覆盖率样本| COV[store/capacity.go]
    COV -->|只读 CoverageReport| API_COV[api/router.go /api/v1/system/coverage]
    BENCH[cmd/capbench] -->|1000/1700/4600 压测| COL

    CFG[app/config.py 涨停阈值表] -->|LIMIT_UP_THRESHOLDS| TRK_SVC[services/track_service.py]
    TRK_SVC -->|open_*_return + is_buyable| TRK_DB[(SQLite track_results)]
    TRK_DB -->|TrackSummary| API_TRK[api/tracking.py]

    TR_SEG[trainer.py early_stop 段] -->|raw_scores + y_early| CAL[ml/calibrator.py]
    CAL -->|calibrator_YYYYMMDD.pkl| MOD[(models/ sidecar)]
    MOD -->|校准概率 + raw_score| PRED[ml/predictor.py -> model_predictions]
    PRED -->|宽候选池| FLT[services/tradability_filter.py]
    FLT -->|过滤后候选 + 评级| LLM[services/llm_service.py]
```

| 节点 | 允许条件 | 禁止行为（MUST NOT） | 精确标识 |
|---|---|---|---|
| `TDX` / `FO` | 仅依赖 `internal/model` 与标准库/`golang.org/x/text` | `internal/provider` 导入 `store`/`engine`/`api`/`indicators` | `tdx_tcp` / `FailoverQuoteProvider` / `FailoverHubProvider` |
| `COV` / `BENCH` | `store/capacity.go` 纯内存统计；`cmd/capbench` 输出到 stdout | 在 `server-go/` 非授权符号中新增文件写入违反 `G2-FILE-WRITE` | `model.CoverageReport` / `store.CoverageTracker` |
| `TRK_DB` | `database.py:init_db` 通过 `PRAGMA table_info` 自动增量 `ALTER TABLE` 兼容旧库 | 删除或重建存量 `track_results`/`model_predictions` 表导致丢数据 | `_ensure_sqlite_columns` |
| `MOD` / `PRED` | `model_YYYYMMDD.pkl` 保持 `lgb.Booster` 原格式，校准器存于 `calibrator_YYYYMMDD.pkl` | 在 `save_model` 之外新增未登记文件写符号；加载未来日期校准器 | `app.ml.trainer:save_model` |

## 3. 编号技术裁定与接口契约

### 决策 D1（XUE-16 · 通达信 TCP 备源与自动 Failover）
- **裁定**：
  - 在 `server-go/internal/provider/tdx_codec.go` 实现通达信 TCP 二进制帧编解码（握手、`0x10` zlib 解压、价格/成交量变长编码、五档行情 `0x053e`、分笔成交 `0x0fc5`、GBK 名称解码）。
  - 在 `server-go/internal/provider/tdx.go` 实现 `TDXProvider`（实现 `QuoteProvider` 与 `FetchStockTicks`），内置默认 TDX 行情主机清单并支持 `HUB_TDX_HOSTS` 覆盖，提供 `SelectFastestHost(ctx)` TCP 测速择优、连接复用与断线自动切节点、独立 `CircuitBreaker("tdx_tcp", 3, 30s)`。建连与测速在首次请求或显式调用时惰性触发。
  - 在 `server-go/internal/provider/failover.go` 实现 `FailoverQuoteProvider` 与 `FailoverHubProvider`（`FailoverMode`: `off` / `auto` / `tdx_only`）：`auto` 模式下主源失败或返回 `ErrCircuitOpen` 时自动切换至 `TDXProvider` 拉取五档/分笔，并通过 `DetailHealths() []model.ProviderHealth` 暴露全部主/备源健康状态。
  - 在 `server-go/internal/config/config.go` 新增 `TDXMode`（`HUB_TDX_MODE`，默认 `"auto"`）、`TDXHosts`（`HUB_TDX_HOSTS`）、`TDXTimeoutMs`（`HUB_TDX_TIMEOUT_MS`，默认 `3000`），并在 `server-go/cmd/server/main.go` 完成装配与 `-tdx-smoke` 实盘探针入口。
- **禁止项**：`internal/provider` MUST NOT 导入 `store`/`engine`/`api`/`indicators`；服务启动 MUST NOT 同步阻塞在公网 TDX 测速；单测 MUST NOT 依赖外部真实 TDX 网络（必须使用本地回环 TCP Mock Server）。
- **对应**：`Q_MODE`、`Q_TDX`、`specs/tdx-failover/spec.md` T1~T4。

### 决策 D2（XUE-27 · 千股容量离线压测与实盘覆盖率遥测）
- **裁定**：
  - 在 `server-go/internal/model/capacity.go` 定义 `CapacityTierResult`、`StockCoverageGap`、`CoverageReport`；在 `server-go/internal/store/capacity.go` 实现线程安全内存遥测器 `CoverageTracker`，分别统计：
    1. L1/L3 轮询成功次数与失败次数（`poll_attempts` / `poll_successes` / `poll_success_rate`）；
    2. 焦点池五档按在池有效时段为分母的采样覆盖率（`quote_expected_samples` / `quote_observed_samples` / `quote_coverage_pct`，附 `target_pct: 99.0`、`target_provisional: true`）与每股缺口明细 `per_stock_gaps`；
    3. 分笔采集尝试/成功/空集计数与显式状态 `tick_completeness_status: "unverified_no_ground_truth"`（无独立真值时不宣称完整）；
    4. 盘后归档耗时与缺口统计。
  - 在 `server-go/internal/engine/collector.go` 挂载可选 `Coverage *store.CoverageTracker` 记录 L1/L3/Archive 遥测，并将 `ProviderHealths()` 泛化为检查 `interface{ DetailHealths() []model.ProviderHealth }`（同时覆盖 `c.quotes` 与 `c.hub`）。
  - 在 `server-go/internal/api/router.go` 新增只读路由 `GET /api/v1/system/coverage` 返回 `model.CoverageReport`。
  - 在 `server-go/cmd/capbench/main.go` 实现可复现离线压测命令，针对 **1,000 / 1,700 / 4,600** 只监控池规模驱动真实 `HotStore` + `ColdStore`（临时目录 SQLite）+ `Collector` 完成多轮 L1/L3 采集与盘后归档，记录并向 stdout 输出 JSON/Markdown 报告（轮询时延 p50/p95/max、HeapAlloc/HeapSys/RSS、CPU 耗时、SQLite 与 books 磁盘占用、归档耗时、每股缺口、未达标限制与 2C2G/4C8G 容量建议）。
- **禁止项**：`store/capacity.go` MUST NOT 导入 `provider`/`indicators` 或写磁盘；`GET /api/v1/system/coverage` MUST NOT 触发外部请求或 SQLite 写入；`cmd/capbench` MUST NOT 在非测试路径向仓库工作区写入未登记文件（使用 `os.Stdout` 或 `os.MkdirTemp` 仅做临时 SQLite 并在结束后清理）。
- **对应**：`C_RUN`、`Q_COV`、`API_COV`、`specs/capacity-verification/spec.md` C1~C3。

### 决策 D3（XUE-18 · T+1 开盘买入口径与涨停阈值配置化）
- **裁定**：
  - 在 `app/config.py` 新增集中配置 `LIMIT_UP_THRESHOLDS`（默认值 `{"st": 4.8, "star_chinext": 19.6, "bse": 29.4, "main": 9.8}`，支持 `LIMIT_UP_THRESHOLD_ST` / `LIMIT_UP_THRESHOLD_STAR_CHINEXT` / `LIMIT_UP_THRESHOLD_BSE` / `LIMIT_UP_THRESHOLD_MAIN` 覆盖）；`app/services/track_service.py:get_limit_up_threshold` 统一读取该配置表。
  - 在 `app/models/orm.py:TrackResult` 新增可空列：`low_price`、`open_max_return`、`open_close_return`、`is_buyable`、`buyability_reason`；在 `app/models/database.py:init_db` 中新增通用幂等列迁移 `_ensure_sqlite_columns(engine, Base)`（基于 `PRAGMA table_info` 自动对存量 SQLite 表补齐缺失可空列）。
  - 在 `TrackService._compute_tracking` 中保持原 `max_return` / `close_return` / `is_hit` 不变，新增 T+1 开盘买入判定：
    - 无同日行情：`is_buyable=None`, `buyability_reason="missing_quote"`, `open_max_return=None`, `open_close_return=None`；
    - `open_price` 缺失或 `<= 0`：`is_buyable=0`, `buyability_reason="invalid_open_price"`, `open_max_return=None`, `open_close_return=None`；
    - `pre_close > 0` 且 `(open_price - pre_close)/pre_close*100 >= threshold` 且全日未低于开盘涨停价（`low_price is not None and low_price >= open_price - 1e-6`，或 `low_price is None` 且 `open == high == close`）：判定 T+1 一字涨停不可买，`is_buyable=0`, `buyability_reason="t1_one_word_limit_up"`, `open_max_return=None`, `open_close_return=None`；
    - 其余情形可买入：`is_buyable=1`, `buyability_reason="buyable"`（若开盘触涨停但盘中开板 `low < open`，标记 `"buyable_reopened"`），按 `(high - open)/open*100` 与 `(close - open)/open*100` 计算两位小数 `open_max_return` / `open_close_return`。
  - 在 `app/repository/track_repo.py`、`app/schemas/responses.py`（`TrackResultOut` / `TrackSummary`）及 `app/api/tracking.py` 透出上述可选字段与可买入样本统计（`buyable_count`、`unbuyable_count`、`avg_open_max_return`、`avg_open_close_return`）。
- **禁止项**：MUST NOT 修改 `max_return` / `close_return` / `is_hit` 既有计算口径；MUST NOT 把 `is_buyable=0` 的一字板计入 `avg_open_max_return` / `avg_open_close_return`；MUST NOT 破坏存量 SQLite 表数据。
- **对应**：`T_REC`、`T_ONE`、`specs/track-open-return/spec.md` K1~K3。

### 决策 D4（XUE-19 · 可成交性硬过滤与无泄漏概率重校准）
- **裁定**：
  - 新增 `app/services/tradability_filter.py` 定义 `TradabilityConfig`（默认 `max_seal_ratio=0.08`、`one_word_max_range_pct=0.1`、`one_word_max_turnover_pct=2.0`、`high_turnover_pct=5.0`、`high_range_pct=3.0`，均支持环境变量覆盖）、`TradabilityResult` 与 `evaluate_tradability` / `filter_tradable_candidates`：
    - 满足以下任一条件硬剔除（`tradable=False, rating="untradable"`）：① T 日全天一字板（`DailyLimitUp` 四价齐全且 `open==high==low==close>0`，或无 OHLC 时 `board_time_minutes==0` 且 `day_range_pct<=0.1` 且 `turnover_rate is None or turnover_rate<=2.0`）；② 封单/流通比 `>= max_seal_ratio`。
    - 通过硬过滤的标的按换手与振幅评为 `high`（换手充分/开板回封）、`medium`（一般可买）、`low`（偏紧缩量）。
  - 改造 `app/services/llm_service.py`：在构建候选文本前拉取宽候选池（`max(top_n*3, 60)`）执行硬过滤，仅将可买候选按 Top-N 与可成交性评级送入 LLM；在 `recommend()` 解析响应后增加防幻觉门卫，过滤任何被硬剔除的不可买代码。
  - 新增 `app/ml/calibrator.py` 实现 `ProbabilityCalibrator`、`fit_calibrator(raw_scores, y_true, method="auto")`（支持 `platt` / `isotonic`，默认 `platt` 以保证小样本平滑单调）与 `compute_calibration_metrics(y_true, probs)`（返回 `brier_score`、`ece`、`calibration_slope`、`calibration_intercept`）。
  - 改造 `app/ml/trainer.py`：保留 `scale_pos_weight`；在 `run_rolling_train` 中严格使用 **`X_early, y_early`** 拟合校准器（零 holdout 泄漏）；在 `save_model(model, version, calibrator=None)` 保持 `model_{version}.pkl` 为原 `lgb.Booster` 并将校准器写入同目录 `calibrator_{version}.pkl`；在 `evaluate_model` 输出校准后 holdout 指标（`brier_score`、`raw_brier_score`、`ece`、`calibration_slope`、`calibration_intercept`）。
  - 改造 `app/ml/predictor.py`、`app/models/orm.py:ModelPrediction`、`app/repository/prediction_repo.py`、`app/schemas/responses.py:PredictionOut`、`app/api/predictions.py`：新增可空字段 `raw_score` 与 `calibration_method`；`limit_up_prob` 在存在校准器时存校准概率（无校准器时兼容回落原始分并标 `calibration_method="uncalibrated"`），清晰区分校准概率与原始排序分。
- **禁止项**：MUST NOT 使用 `X_holdout, y_holdout` 拟合或调参校准器；MUST NOT 破坏旧版 `models/model_*.pkl` 无 sidecar 时的加载与预测；MUST NOT 误杀高换手秒板（如 `turnover_rate=5.5%, seal_strength=0.03`）；MUST NOT 在 `save_model` 之外新增未登记模型文件写符号。
- **对应**：`M_CAL`、`F_FLT`、`specs/tradability-calibration/spec.md` F1~F4。

### 决策 D5（集成、架构门禁与验证）
- **裁定**：四路并行开发均不修改 `tools/architecture/`；由协调者在集成阶段审查新增契约与依赖（`TrackResult`、`ModelPrediction`、`TrackResultOut`、`TrackSummary`、`PredictionOut`、`model/capacity.go`），升级架构契约至 `2026-12-21.4`，保证 `violation=0, governance=0, unable=0`，并执行 Go/Python 全量测试、离线三档压测与实盘 TDX 探针验证后同步 Linear。
- **禁止项**：MUST NOT 放行整目录豁免或关闭现有门禁。

## 4. 测试矩阵

| 场景 | 层级 | 断言要点 |
|---|---|---|
| T1 TDX 编解码与本地 Mock Server | Go provider 单测 | 本地 TCP Mock Server 覆盖握手、zlib 解压、五档盘口、指数、分笔成交与大单判定 |
| T2 TDX 测速择优与断线切节点 | Go provider 单测 | 慢节点/故障节点自动切快节点；中途 EOF 自动重连或切备节点 |
| T3 主源熔断自动 Failover | Go provider 单测 | 腾讯/东财失败或 `ErrCircuitOpen` 时无感切 TDX；`off` 不切、`tdx_only` 直连 TDX；`DetailHealths` 完整上报 |
| C1 三档离线容量压测 | Go `cmd/capbench` + test | 1,000 / 1,700 / 4,600 规模跑通并输出时延、内存、CPU、磁盘、归档耗时与缺口 |
| C2 覆盖率口径与只读接口 | Go store + api 单测 | 区分轮询成功、五档在池分母覆盖率、无真值分笔 `unverified_no_ground_truth`；`GET /api/v1/system/coverage` 零副作用 |
| K1 T+1 开盘买入与一字板不可买 | Python service + repo 单测 | 高开可买算准 `open_max/open_close`；T+1 一字涨停 `is_buyable=0` 且 `open_*=None`；开板回封可买；旧库 `init_db` 自动加列 |
| K2 涨停阈值统一配置 | Python config + service 单测 | 覆盖主板/创业科创/北交/ST 默认值与环境变量覆写 |
| F1 可成交性硬过滤与防幻觉 | Python filter + LLMService 单测 | OHLC 全天一字板与高封单比硬剔除；换手板保留并分级；LLM 幻觉返回被剔除代码时拦截 |
| F2 概率重校准与无泄漏隔离 | Python calibrator + trainer + predictor 单测 | Platt/Isotonic 校准后 holdout 校准斜率接近 1 且 Brier 改善；早停段拟合不碰 holdout；旧 `.pkl` 无 sidecar 兼容降级 |
