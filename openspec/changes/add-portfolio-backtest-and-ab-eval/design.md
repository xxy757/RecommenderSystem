# D1 · XUE-20 组合级双基准回测与 LLM vs 纯模型 Top-3 对照实验

## 设计确认

- **版本与状态**：D1（2026-12-21），已确认推进。
- **确认依据**：2026-12-21 本会话用户审阅 XUE-20 简述及两项金融口径默认值（纯模型 Top-3 默认采用同口径可成交性硬过滤后前 3 名并附带原始 Top-3 参考；默认 0% 无摩擦基准并支持切换扣除双边 0.15% 费率）并明确回复「开工」。
- **范围约束**：仅实现本次确认的业务流程、数据流与验收场景，严禁改动生产 `.env`、生产 `data/stock_advisor.db` 及既有 `track_results` 唯一约束；严禁引入未来函数或隐式补造缺失行情。
- **行为规格**：`specs/portfolio-backtest-and-ab/spec.md`。

## 1. 业务流程图

```mermaid
flowchart TD
    R_IN[推荐日 rec_date] --> CAL{is_session 且 next_session 存在?}
    CAL -->|否| SKIP[跳过 不跨日替代]
    CAL -->|是| TRK_D[精确下一交易日 track_date]

    TRK_D --> SEL_AB[读取 rec_date 当日 model_predictions]
    SEL_AB --> FLT[可成交性硬过滤 evaluate_tradability]
    FLT --> M_FILT[model_top3_filtered 前3]
    SEL_AB --> M_RAW[model_top3_raw 原始前3]

    M_FILT --> EVAL[按 T+1 开盘可买规则计算收益与命中]
    M_RAW --> EVAL
    EVAL --> SAVE_AB[(写入 model_ab_track_results)]

    TRK_D --> BT_SRC[聚合 LLM track_results + model_ab_track_results + daily_limit_up + CSI300]
    BT_SRC --> BT_BUY{当日存在可买标的?}
    BT_BUY -->|有可买| BT_RET[等权 open_close_return - cost_bps/100]
    BT_BUY -->|全一字不可买| BT_CASH[空仓日 daily_return = 0.0 净值不变]
    BT_BUY -->|行情缺失| BT_NULL[daily_return = null 不伪造 净值延续]

    BT_RET --> BT_NAV[递推净值 NAV 与峰值回撤 Drawdown]
    BT_CASH --> BT_NAV
    BT_NULL --> BT_NAV
    BT_NAV --> SAVE_BT[(幂等写入 backtest_daily: 0bps / 15bps)]
    SAVE_BT --> API_RO[Go & Python 只读汇总 API]
    API_RO --> UI_REC[macOS ⌘5 四曲线对照图 + KPI 对比条]
```

| 节点 | 允许条件 | 禁止行为（MUST NOT） | 精确状态/口径 |
|---|---|---|---|
| `CAL` | 仅接受 `is_session(rec_date)` 且 `track_date == next_session(rec_date)` | 纳入跨日错位行（如 `12-07 -> 12-15`）或使用未来日期收盘价 | 跨日脏行自动过滤，零未来函数 |
| `FLT` | `model_top3_filtered` 复用 `evaluate_tradability` 硬剔除 T 日一字板/过高封单比 | 用 T+1 信息反向筛选 T 日候选股 | 控制变量公平对照 LLM 终审 |
| `BT_BUY` | T+1 一字涨停 `is_buyable=0` 从可买等权池剔除；全不可买按空仓 `0.0%` 记；行情缺失记 `null` | 把一字板买不进的高涨幅计入可实现净值，或把缺失沪深 300 伪造为 `0.0%` | `buyable_count` / `unbuyable_count` / `cash_days` 分列 |
| `API_RO` | Go `GET /api/v1/backtest/summary` 严格只读 SQLite `backtest_daily` | Go 查询端点写库或调用外部网络接口 | 表不存在或无数据时返回空汇总（HTTP 200） |

## 2. 数据流图

```mermaid
flowchart LR
    T_REC[(track_results)] -->|LLM 推荐日表现| BT_SVC[app/services/backtest_service.py]
    T_PRED[(model_predictions + stock_features + daily_limit_up)] -->|T 日候选与可成交性过滤| BT_SVC
    Q_BARS[本地 hub_daily_bars / 可选 DuckDB / AKShare] -->|T+1 OHLC + CSI300| BT_SVC
    BT_SVC -->|仅通过 repository 写| BT_REPO[app/repository/backtest_repo.py]
    BT_REPO --> DB_AB[(model_ab_track_results)]
    BT_REPO --> DB_BT[(backtest_daily)]
    DB_BT -->|只读 SQL| GO_STORE[server-go/internal/store/backtest.go]
    T_REC -->|只读 SQL 兼容新列| GO_STORE2[server-go/internal/store/sqlite.go]
    GO_STORE --> GO_API[GET /api/v1/backtest/summary]
    GO_STORE2 --> GO_API2[GET /api/v1/tracking/performance]
    GO_API --> CLIENT[client-macos Recommender 四曲线 + A/B 指标]
    GO_API2 --> CLIENT
    BT_SVC --> PY_API[FastAPI GET /api/backtest/summary]
```

## 3. 编号技术裁定与接口契约

### 决策 D1（Python 表结构、Repository 独占写入权与回测算法）
- **裁定**：
  - 在 `app/models/orm.py` 新增两张 ORM 表：`ModelABTrackResult`（`model_ab_track_results`，唯一约束 `(rec_date, track_date, strategy, stock_code)`）与 `BacktestDaily`（`backtest_daily`，唯一约束 `(rec_date, track_date, strategy, cost_bps)`）。
  - 新增 `app/repository/backtest_repo.py` 独占 `model_ab_track_results` 与 `backtest_daily` 写入权（在 `tools/architecture/manifest.json` 注册 `table_owners`），并提供只读读取 `hub_daily_bars` / `daily_limit_up` / `model_predictions` / `track_results` / `backtest_daily` 的查询方法。
  - 新增 `app/services/backtest_service.py`：
    - 复用 `app/services/tradability_filter.evaluate_tradability` 构建同日 `model_top3_filtered` 与 `model_top3_raw`；
    - 复用与 `TrackService` 一致的 T+1 开盘可买判定规则（`open_close_return`、`is_buyable`、`buyability_reason`、`is_hit`）；
    - 支持可注入行情提供器（优先顺序：同日 `track_results` 完整 OHLC → SQLite `hub_daily_bars` → 可选本地只读 DuckDB 历史日线 → `allow_network=True` 时回落 `akshare_client`），单测与默认离线复算零网络依赖；
    - 对 `llm`、`model_top3_filtered`、`model_top3_raw`、`benchmark_limit_up`、`benchmark_csi300` 五条序列按 `cost_bps in (0.0, 15.0)` 幂等落表 `backtest_daily`（基准 `benchmark_csi300` 按同期 `track_date` 指数收盘涨跌幅 `(close - pre_close)/pre_close*100` 计算且不扣策略换手成本；已有库内 `benchmark_csi300` 数值在离线增量重算时保留不丢失）；
    - 计算各策略累计收益、最大回撤（`<= 0`）、胜率、盈亏比、超额收益，以及 `ab_comparison`（`llm_vs_model_top3_filtered` 与 `llm_vs_model_top3_raw` 在严格对齐重叠交易日上的累计收益差、日均收益差、胜率差、命中率差与最大回撤差）。
  - 在 `app/external/akshare_client.py` 新增 `fetch_index_daily(symbol="sh000300", start_date=..., end_date=...)` 获取沪深 300 日线并计算 `pre_close` / `pct_change`。
  - 新增 `app/api/backtest.py` 并挂载至 `app/api/router.py`（仅导入 `app.services.backtest_service` 与 `app.schemas.responses`，满足 `G1-PY-API` 零违规零新增债务）。
  - 在 `app/services/track_service.py` 中 `track_yesterday` 完成 LLM 跟踪后，静默执行同日纯模型 Top-3 追踪并增量刷新 `backtest_daily`（`allow_network=False`，零阻断既有 Step 7 返回值与全部存量单测）。
- **禁止项**：MUST NOT 修改 `track_results` 唯一约束；MUST NOT 从 `services` 直接执行 SQL/ORM 写表（一律经 `BacktestRepository`）；MUST NOT 从 `app/api/backtest.py` 直接导入 `app.repository`。

### 决策 D2（Go 只读网关与 TrackSummary 兼容升级）
- **裁定**：
  - 在 `server-go/internal/model/types.go` 为 `TrackResultItem` 与 `TrackSummary` 增加向后兼容可选字段（`low_price`、`open_max_return`、`open_close_return`、`is_buyable`、`buyability_reason`；`buyable_count`、`unbuyable_count`、`avg_open_max_return`、`avg_open_close_return`），在 `server-go/internal/store/sqlite.go:GetTrackingSummary` 中通过 `PRAGMA table_info(track_results)` 动态检测列存在性，确保不含新列的旧库仍能无报错查询。
  - 新增 `server-go/internal/model/backtest.go` 定义 `BacktestStrategyMetrics`、`BacktestABDiff`、`BacktestABComparison`、`BacktestPoint`、`BacktestSummary`。
  - 新增 `server-go/internal/store/backtest.go:GetBacktestSummary(ctx, startDate, endDate string, costBps float64)` 纯只读读取 `backtest_daily`（若表不存在或无记录返回空结构不报错），并在 Go 端校验 `track_date == nextTradingDate(cal, rec_date)` 后聚合统计指标与 A/B 差异（若指定 `cost_bps` 精确命中则直接读取，否则由 `0bps` 行的 `gross_daily_return` 确定性扣费派生，确保任意费率查询一致）。
  - 在 `server-go/internal/api/router.go` 注册鉴权只读端点 `GET /api/v1/backtest/summary?start=...&end=...&cost_bps=0`。
- **禁止项**：Go 端 MUST NOT 写入 `backtest_daily` 或 `model_ab_track_results`；`GET /api/v1/backtest/summary` MUST NOT 发起上游 HTTP/TCP 请求。

### 决策 D3（macOS 客户端 `⌘5 AI 选股推荐` 四曲线与 A/B 展示）
- **裁定**：
  - `client-macos/src/types/api.ts` 与 `services/api.ts` 新增 `BacktestSummary` 等类型及 `getBacktestSummary(opts)`，并补齐 `TrackResultItem` / `TrackSummary` 可选字段。
  - `client-macos/src/pages/Recommender/index.tsx` 升级右下角「组合净值与双基准对照」卡片：
    - 顶部提供费率切换：`0% 无成本` | `0.15% 含双边费率`（使用 `reqSeq` + `AbortController` 防并发切费率竞态）；
    - KPI 摘要条展示：**LLM 累计收益 / 最大回撤 / 胜率 / 盈亏比** 与 **LLM vs 纯模型 Top-3 超额差**（高亮正负）；
    - ECharts 同图叠加 4 条曲线：**LLM 精选**、**纯模型 Top-3 (可买过滤)**、**全买涨停池基准**、**沪深 300 基准**（如后端有 `model_top3_raw` 可在图例中可选展开）；当 `backtest_daily` 为空时保留清晰的空态引导提示（不再误用旧 `close_return` 伪装成开盘可买净值）；
    - `T+1 跟踪明细` 表格增加「开盘→收盘」可实现收益与「可买 / 一字不可买」标签列。
  - 在 `client-macos/scripts/verify_replay_isolation.mjs` 新增真实 Chrome CDP 场景验证 `⌘5` 回测四曲线、费率切换与零报错渲染。

## 4. 测试矩阵

| 场景 | 层级 | 断言要点 |
|---|---|---|
| B1 组合净值、一字板不可买与双基准 | Python 单测 (`tests/test_backtest.py`) | T+1 可买等权净值、全一字不可买空仓 `0%`、最大回撤/胜率/盈亏比、`0bps` vs `15bps` 费率扣减、全买涨停池 & 沪深 300 双基准对齐且缺失不造假 |
| B2 零未来函数与跨日脏行过滤 | Python + Go 单测 | 跨日脏行（如 `12-07 -> 12-15`）在 Python 与 Go 读取路径均被剔除；`model_top3_filtered` 仅用 T 日特征剔除一字板 |
| B3 LLM vs 纯模型 Top-3 A/B 差异 | Python + Go 单测 | 重叠交易日上的收益差、胜率差、命中率差与回撤差精确一致；`model_ab_track_results` 幂等写入且不影响 `track_results` |
| B4 Go 兼容旧表与只读回测 API | Go `-race` 单测 | 缺新列旧 `track_results` 与含新列库均可正常查询；`GET /api/v1/backtest/summary` 缺失表返回空 200、有表返回四曲线与 A/B 差异 |
| B5 客户端四曲线与费率切换 | TS `tsc` + `vite build` + Chrome CDP | `⌘5` 渲染四曲线与 KPI 对比条，切换 `0%` ↔ `0.15%` 触发新查询并刷新数值，无控制台报错 |
| B6 真实历史离线回放验收 | 临时副本离线脚本 | 在 `data/stock_advisor.db` 临时副本 + 只读 `data/history/market.duckdb` 上跑出完整历史回测与对照报表，核验原库 SHA-256 不变 |
