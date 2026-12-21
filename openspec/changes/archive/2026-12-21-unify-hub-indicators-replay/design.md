# D1 · 第三批：统一调度、独立指标体系与复盘隔离（XUE-15 / XUE-26 / XUE-28）

## 设计确认

- **版本与状态**：D1（2026-12-21），已确认推进。
- **确认依据**：依据 [架构总设计 D1](../define-stockadvisor-architecture/design.md)、[代码审查 R02/R04/R06/R09/R10](../define-stockadvisor-architecture/review.md)、Linear 票据 [XUE-15](https://linear.app/xxxue/issue/XUE-15)、[XUE-26](https://linear.app/xxxue/issue/XUE-26)、[XUE-28](https://linear.app/xxxue/issue/XUE-28)，以及 2026-12-21 本会话用户确认在清理旧 Orca 临时工作区后继续按 Orca + Pi 并行推进本批开发。
- **范围约束**：仅实现本次已确定的业务流程、数据流和验收场景。不自行增加未被需求支持的业务分支、状态、自动重试、降级兜底、缓存、兼容层、后台任务或架构抽象。优先沿用项目结构和现有能力，采用满足验收条件的最小实现。
- **行为规格**：`specs/hub-scheduling/spec.md`、`specs/indicators/spec.md`、`specs/replay-isolation/spec.md`。

## 1. 业务流程图

```mermaid
flowchart TD
    S_BOOT[Go 中台启动] --> S_CACHE{hub_stock_universe 有缓存?}
    S_CACHE -->|是| S_L1[3秒内恢复全市场 L1 扫描]
    S_CACHE -->|否| S_FETCH[拉取全市场清单并落库] --> S_L1

    S_L1 --> I_EVAL[indicators 纯计算情绪 v2/v1 与滚动规则]
    I_EVAL --> I_CHK{必需分项完整且分母有效?}
    I_CHK -->|是| I_OK[产出数值分 0..100 与周期阶段]
    I_CHK -->|否| I_NULL[产出 null 分、unavailable 及缺失原因]

    I_OK --> P_ARCH[盘后归档与发布快照]
    I_NULL --> P_ARCH
    P_ARCH --> W_RUN[Go 单调度触发 Python --from-hub]
    W_RUN --> W_HUB{中台当日数据就绪?}
    W_HUB -->|是| W_PIPE[零 AKShare 调用完成流水线]
    W_HUB -->|否| W_ERR[显式失败 禁止静默回落 AKShare]

    U_REQ[客户端 / 只读端查询] --> U_MODE{实时还是历史复盘?}
    U_MODE -->|实时| U_LIVE[校验 seq/code 后渲染并订阅 WS]
    U_MODE -->|历史| U_REP[仅读冷库该日切片 禁用 WS 覆盖与刷新写入]
```

| 节点 | 允许条件 | 禁止行为（MUST NOT） | 精确状态/错误 |
|---|---|---|---|
| `S_CACHE` | 缓存有效时直接恢复 `HotStore` 代码表，保留 `main_net_inflow` 可空语义 | 重启阻塞等待 55 页东财拉取；将缺失资金流写为 0 | `restored` / `empty_cache` |
| `I_CHK` | 4 项齐全且分母 > 0 时计算 `0..100`（`0.0` 为合法冰点） | 全缺失返回 `60.0`；将 `null` 强转 `0`；前端重算阶段 | `complete` / `partial` / `missing` |
| `W_HUB` | `hub_limit_pools` / `hub_sentiment_daily` 与当日快照一致（完整空池合法） | `from_hub=True` 缺失时静默回落 AKShare；启用双定时器 | `HubDataUnavailableError` / `error` |
| `U_MODE` | 按 `(mode, trade_date, code, version, seq)` 匹配响应与 WS | 历史模式回落 `HotStore` / `activeSummary`；`readonly=true` 触发外网抓取或写库 | `mode: "live" \| "replay"` |

## 2. 数据流图

```mermaid
flowchart LR
    U_PROV[东财/同花顺清单] -->|UniverseStock| U_ENG[engine/universe.go]
    U_ENG -->|读写缓存| DB_UNI[(SQLite hub_stock_universe)]
    DB_UNI -->|重启恢复| HOT[HotStore 纯内存态]

    HOT -->|OverviewInputs| IND_GO[Go internal/indicators]
    DB_BARS[(SQLite hub_daily_bars/pools)] -->|LoadRollingInputs| IND_GO
    IND_GO -->|MarketOverview / SentimentPoint| HOT
    IND_GO -->|版本化指标 v1/v2| DB_IND[(SQLite hub_indicator_sentiment_*)]

    HIST_DUCK[(DuckDB / Parquet)] -->|统一 FocusRules| IND_PY[Python app/indicators]
    IND_PY -->|按日情绪回算 & 滚动回放| HIST_OUT[history_build 产物与覆盖报告]

    DB_HUB[(SQLite hub_limit_pools / hub_sentiment_daily)] -->|只读 --from-hub| PY_REPO[app/repository/hub_source.py]
    PY_REPO -->|DataFrame + Sentiment| PY_SVC[DataService -> LimitUp/SentimentRepo]

    DB_IND -->|按日期/版本/截止日只读| API_REP[Go store/replay.go + api/router.go]
    API_REP -->|带 mode/missing_fields 响应| UI_CTX[HubContext & Pages 按 seq 隔离]
```

| 节点 | 允许条件 | 禁止行为（MUST NOT） | 精确状态 |
|---|---|---|---|
| `IND_GO` / `IND_PY` | 仅依赖值类型与交易日历；跨语言共享黄金样例 | 导入 `store`/`provider`/`config`/`time.Now()`/ORM/网络 | `market.sentiment.v2` / `v1` / `focus.rolling.v1` |
| `HOT` | 仅做状态存储与只读投影，使用 `model` 值规则 | 导入 `internal/provider` 或内嵌情绪公式 | `0 store->provider edges` |
| `PY_REPO` | `?mode=ro` 只读查询 `hub_*` 表 | 直接写 `hub_*` 表或调用 `akshare_client` | `read_only` |
| `API_REP` | 历史日期与 `readonly=true` 零外部请求、零 SQLite 写入 | GET 触发 `FetchFocusOnDemand` / `FetchSectorConstituents` / `UpsertStockSectorMappings` | `orderbook_available: false` |

## 3. 跨模块交互时序与版本切换

```mermaid
sequenceDiagram
    participant UI as macOS Client
    participant API as Go API (router.go)
    participant REP as ColdStore (replay.go)
    participant HOT as HotStore (live)

    UI->>API: GET /api/v1/focus/000001?date=2026-12-18 (seq=1)
    UI->>API: GET /api/v1/focus/000002?date=2026-12-18 (seq=2)
    API->>REP: GetFocusTicks + GetFocusSealHistory + GetDailyBar
    REP-->>API: 000002 archive (orderbook_available=false)
    API-->>UI: 000002 replay response (seq=2 -> 应用)
    API-->>UI: 000001 late response (seq=1 -> 丢弃)
    Note over UI,HOT: 历史模式下收到的 WS live 帧只更新 live 状态槽，绝不覆盖复盘视图
```

## 4. 编号技术裁定与接口契约

### 决策 D1（XUE-15 · 全市场代码表缓存）
- **裁定**：新增 `server-go/internal/store/universe.go` 定义表 `hub_stock_universe(code TEXT PRIMARY KEY, market TEXT NOT NULL, name TEXT NOT NULL, main_net_inflow REAL, super_large_inflow REAL, updated_at TEXT NOT NULL)` 与值结构 `store.UniverseRecord`，方法 `ColdStore.SaveUniverse` / `ColdStore.LoadUniverse`；新增 `server-go/internal/engine/universe.go` 提供 `Collector.RestoreUniverseCache` / `Collector.PersistUniverseCache`；`server-go/internal/scheduler/scheduler.go:Run` 启动时先恢复缓存再触发 `RefreshL1`。
- **禁止项**：`store/universe.go` MUST NOT 导入 `internal/provider`；MUST NOT 把缺失的资金流指针写入数值 `0`（必须存 SQL `NULL`）。
- **对应**：`S_CACHE`、`specs/hub-scheduling/spec.md` H1。

### 决策 D2（XUE-15 · Python Worker `--from-hub` 复用与旧调度收口）
- **裁定**：
  - `app/config.py` 新增 `ENABLE_EMBEDDED_SCHEDULER`（默认 `False`）；`app/main.py:lifespan` 仅在其为 `True` 时启动 `BackgroundScheduler`，否则 `app.state.scheduler = None`。
  - `scheduler.py` 标记废弃，`start_scheduler()` / `__main__` 默认拒绝运行并提示迁移到 Go 调度器（仅在显式 `ALLOW_LEGACY_SCHEDULER=true` 或 `--allow-legacy` 时放行）。
  - 新增只读仓储 `app/repository/hub_source.py`（`HubDataUnavailableError`、`load_hub_day_data(db_path, trade_date, snapshot_id=None)`），`run_pipeline.py` 新增 `--from-hub`，经 `PipelineService.run_full_pipeline(..., from_hub=...)` 传入 `DataService.fetch_and_save(..., from_hub=...)`；`server-go/internal/worker/python_worker.go` 新增 `FromHub bool`（`DBPath != ""` 时默认传入 `--from-hub`）。
- **禁止项**：`from_hub=True` 时 MUST NOT 调用任何 `app.external.akshare_client` 函数；中台当日数据缺失时 MUST NOT 静默回落 AKShare；`hub_source.py` MUST NOT 写任何 `hub_*` 表。
- **对应**：`W_RUN`、`W_HUB`、`specs/hub-scheduling/spec.md` H2/H3。

### 决策 D3（XUE-26 · 独立纯指标包与 `store -> provider` 清零）
- **裁定**：
  - 将 `LimitThresholdPct`、`IsAtLimitUp`、`IsAtLimitDown`、`TouchedLimitUpButBroken`、`MarketPrefix`、`Round2` 迁入 `server-go/internal/model/limit_rules.go`（`provider/limit_rules.go` 保留薄转发兼容）；`model.UniverseStock` 迁入 `server-go/internal/model/types.go`（`provider/provider.go` 保留类型别名 `type UniverseStock = model.UniverseStock`）。`store/hot.go`、`store/rolling.go`、`store/sqlite.go` 完全移除 `internal/provider` 导入。
  - 新建 Go 纯指标包 `server-go/internal/indicators/`（`sentiment.go`、`rolling.go`）与 Python 纯指标包 `app/indicators/`（`sentiment.py`、`rolling.py`）。
  - 版本标识：`market.sentiment.v1`（旧公式对照，全缺失得 `60.0`）、`market.sentiment.v2`（默认权威）、`focus.rolling.v1`（滚动监控规则）。
  - `market.sentiment.v2` 规则：4 分项（广度 35%、涨跌停强度 25%、封板成功度 20%、昨涨停溢价 20%），按 `st_scope`（`include_st` / `exclude_st`）口径统一；任一必需分项缺失或分母为 0 时该分项为 `null`、记录 `missing_reasons`、综合分 `sentiment_score` 为 `null`、`stage="unavailable"`、`stage_label="暂无数据"`、`quality="partial"|"missing"`；全部齐全时返回 `0..100` 两位小数（含真实零分 `0.0`），阶段划分固定为 `<30: freezing/冰点`、`<50: repair/修复`、`<70: ferment/发酵`、`>=70: climax/高潮`。
  - `model.MarketOverview` 与 `model.SentimentPoint` 统一携带：`sentiment_score *float64`、`formula_version`、`sentiment_stage`、`sentiment_stage_label`、`sentiment_quality`、`sentiment_st_scope`、`sentiment_components`（`breadth_score`/`limit_strength_score`/`seal_success_score`/`prev_zt_premium_score` 均为 `*float64`）、`sentiment_missing_reasons`、`snapshot_id`。
  - 新增表 `hub_indicator_sentiment_daily` 与 `hub_indicator_sentiment_1m`（见 `store/indicators.go`），按 `(trade_date[, time_label], formula_version, st_scope)` 存储，v1/v2 共存可回退（配置项 `HUB_SENTIMENT_VERSION` 默认 `market.sentiment.v2`，`HUB_SENTIMENT_ST_SCOPE` 默认 `include_st`）。
- **禁止项**：`internal/indicators` 与 `app/indicators` MUST NOT 访问网络、SQL、文件系统或系统时钟；`v2` MUST NOT 在全缺失时输出 `60.0` 或把 `null` 强转为 `0`；历史情绪回算 MUST NOT 虚构缺失分时；客户端 MUST NOT 自定阶段阈值覆盖后端 `sentiment_stage_label`。
- **对应**：`I_EVAL`、`I_CHK`、`specs/indicators/spec.md` I1~I4。

### 决策 D4（XUE-26 · 滚动监控规则跨端统一）
- **裁定**：Go `indicators.EvaluateRolling` 与 Python `app/indicators/rolling.py` 及 `history_build.py` / `history_verify.py` 共用可配置 `FocusRules`（默认 `hold=10`、`gains=[(5, 20.0), (10, 30.0)]`，支持通过参数或 `HUB_FOCUS_DAYS`/`HUB_SHORT_DAYS`/`HUB_SHORT_GAIN_PCT`/`HUB_LONG_DAYS`/`HUB_LONG_GAIN_PCT` 覆盖）。使用共享跨语言黄金样本 `tests/fixtures/indicator_golden.json` 同时在 `go test` 与 `pytest` 中对账默认配置与非默认配置（如 `hold=7, 5d>=25%, 10d>=35%`）。
- **禁止项**：Python 历史回放 MUST NOT 写死 `5/10/20/30` 忽略配置；`store/rolling.go` MUST NOT 包含选股阈值决策或 `provider` 导入。
- **对应**：`IND_GO`、`IND_PY`、`specs/indicators/spec.md` I3。

### 决策 D5（XUE-28 · 复盘/实时彻底隔离与只读零副作用）
- **裁定**：
  - 新增 `server-go/internal/model/replay.go` 与只读查询层 `server-go/internal/store/replay.go`（`GetMarketOverviewByDate`、`GetSentimentHistoryUntil`、`GetFocusListByDate`、`GetFocusSealHistory`、`GetDailyBarByDateCode`、`GetDailyBarsByDateCodes`、`GetSectorStocksByDate`）。
  - `server-go/internal/api/router.go`：
    - `GET /api/v1/market/overview?date=&version=&st_scope=&readonly=`：历史日期走冷库并带 `mode: "replay"` 及 `missing_fields`；
    - `GET /api/v1/sentiment/history?days=&end_date=&date=&as_of=&version=&st_scope=`：按 `trade_date <= end_date` 截断；
    - `GET /api/v1/sentiment/intraday?date=&version=&st_scope=`：历史日期走冷库并标 `mode: "replay"`；
    - `GET /api/v1/focus?date=`：历史日期走 `GetFocusListByDate`；
    - `GET /api/v1/focus/{code}?date=&large_only=&refresh=&readonly=`：历史日期返回 `{mode: "replay", trade_date, code, ticks, seal_history, daily_bar, orderbook_available: false, missing_fields}`，禁止调用 `FetchFocusOnDemand` 或读 `HotStore`；实时 + `readonly=true` 禁止调用 `FetchFocusOnDemand`；
    - `GET /api/v1/sectors/{code}/stocks?date=&readonly=` 与 `GET /api/v1/market/quote/{code}?date=&readonly=`：历史日期或 `readonly=true` 禁止调用上游 Provider 刷新、禁止写 `hub_stock_sector_map`、历史日期禁止用 `HotStore.Quote` 补全。
  - 前端 `client-macos/src/`：`HubContext` 拆分实时槽与复盘槽；所有页面（`FocusMonitor`、`MarketOverview`、`Sentiment`、`Sectors`）采用单调递增 `reqSeq` + `AbortController` + `(mode, selectedDate, code, version)` 校验；历史模式绝不回落实时 `activeSummary` / `liveOverview` / `intradaySentiment` / `live*Sectors`，明确展示缺五档/缺分时/缺分布提示；切回实时恢复 WS 订阅与刷新。
- **禁止项**：历史复盘 MUST NOT 出现历史标题叠加实时价格；迟到 HTTP/WS 帧 MUST NOT 覆盖新选择；只读研究端（`readonly=true` 或历史日期）MUST NOT 产生任何写库或上游网络刷新副作用。
- **对应**：`U_MODE`、`API_REP`、`UI_CTX`、`specs/replay-isolation/spec.md` R1~R4。

### 决策 D6（集成与门禁）
- **裁定**：三路并发开发均不修改 `tools/architecture/`；由协调者在集成阶段统一审查契约演进（`contracts.json`、`manifest.json`、`dependency_baseline.json`、`go_extract.go`、`ts_sample_check.mjs`），升级契约快照版本至 `2026-12-21.3` 并删除已清零的 3 条 `store -> provider` 旧债例外。
- **禁止项**：MUST NOT 放行整目录豁免或关闭现有门禁检查。

## 5. 测试矩阵

| 场景 | 层级 | 断言要点 |
|---|---|---|
| H1 股票池缓存恢复 | Go store + engine + scheduler | 持久化 5,400 只含 null/0 资金流，模拟重启 <3s 恢复 `HotStore` 且 0 次上游 `RefreshUniverse` 调用 |
| H2 `--from-hub` 复用 | Python repo + service + CLI + Go worker | 完整池/完整空池零 AKShare 调用跑通全流程；缺中台数据显式报错且不回落 AKShare；Go worker 传 `--from-hub` |
| H3 单调度收口 | Python FastAPI lifespan + `scheduler.py` | 默认 `ENABLE_EMBEDDED_SCHEDULER=false` 不启动调度器；`scheduler.py` 默认拒绝启动 |
| I1 情绪公式 v1/v2 边界 | Go + Python 共享黄金样例 | 全缺失 v1=60 / v2=null(`暂无数据`)；真实零 v2=0.0(`冰点`)；部分缺失分项可见；ST 包含/排除；0/30/50/70 边界 |
| I2 指标版本共存与回退 | Go store + collector + API | 同日共存 v1/v2，切换默认版本与 `?version=market.sentiment.v1` 回退一致，历史不覆盖 |
| I3 滚动规则跨端统一 | Go + Python + `history_build` | 默认(5d 20%/10d 30%/10d)与非默认(5d 25%/10d 35%/7d)下 Go 与 Python 成员及触发日逐条一致 |
| I4 历史按日情绪回算 | Python `app/indicators` + `history_build` | 正确披露可计算天数/总天数，不虚构缺失分时 |
| R1 后端复盘与只读零副作用 | Go HTTP handler tests | 历史 overview/focus/ticks/sectors/sentiment 窗口绑定日期；`readonly=true` 下 stub provider/collector 调用次数恒为 0 |
| R2 前端四类竞态与缺失场景 | 真浏览器 DOM 集成测试 | A->B A迟到；实时切历史旧 WS 到达；历史 D1->D2 D1迟到；历史分笔有值且五档缺失；切回实时 WS 正常 |
