# D1 · v0.3.1 标准分时图、320 日前复权日 K、重点池一年日线补齐与客户端 UI 修复

## 设计确认

- **版本与状态**：D1（2026-12-21），已确认推进。
- **确认依据**：2026-12-21 本会话用户审阅实盘截图并明确确认“拉取 320 个交易日（默认展示近 80–90 天）+ 重点监控池（涨停及累计涨幅达标股）拉取一年日 K + 顺手修复前端 UI 缺陷，开始开发”。
- **范围约束**：仅实现本次已确定的业务流程、数据流和验收场景。不自行增加未被需求支持的业务分支、状态、自动重试、降级兜底、缓存、兼容层、后台任务或架构抽象。优先沿用项目结构和现有能力，采用满足验收条件的最小实现。
- **行为规格**：`specs/intraday-minute-and-daily-kline/spec.md`、`specs/focus-ui-and-alert-polish/spec.md`。

## 1. 业务流程图

```mermaid
flowchart TD
    U_SEL[客户端选中股票并选择 Tab] --> U_TAB{分时 / 日K / 封单轨迹}
    U_TAB -->|分时| M_REQ[GET /api/v1/market/minute/code]
    M_REQ --> M_MODE{历史复盘或 readonly?}
    M_MODE -->|是| M_EMPTY[零上游请求 返回 historical_minute_unavailable]
    M_MODE -->|否| M_FETCH[腾讯分时主源 -> TDX 0x0537 备源] --> M_UI[绘制价格+VWAP均价+昨收基准+量柱]

    U_TAB -->|日K| K_REQ[GET /api/v1/market/kline/code?days=320]
    K_REQ --> K_MODE{历史复盘或 readonly?}
    K_MODE -->|是| K_COLD[仅读 SQLite hub_kline_daily <= date] --> K_UI[绘制蜡烛+MA5/10/20/60+量柱 默认显近90天]
    K_MODE -->|否| K_CHK{冷库已有最新320日?}
    K_CHK -->|是| K_UI
    K_CHK -->|否| K_UP[腾讯前复权主源 -> TDX 0x052D 备源 写 hub_kline_daily] --> K_UI

    F_POOL[焦点池入池: 涨停/炸板/累计涨幅达标] --> F_BF[Collector.BackfillFocusKlines]
    F_BF --> F_CNT{库内已有 >=240 根且最新?}
    F_CNT -->|是| F_SKIP[跳过不重复抓]
    F_CNT -->|否| F_SAVE[拉取 320 日前复权写入 hub_kline_daily]

    U_TAB -->|封单轨迹| S_UI[仅盘中追加采样点 盘后强刷不写21:18脏点]
```

| 节点 | 允许条件 | 禁止行为（MUST NOT） | 精确状态/错误 |
|---|---|---|---|
| `M_MODE` / `K_MODE` | 历史日期或 `readonly=true` 严格只读冷库并按 `<= date` 截断 | 历史/只读请求触发上游 HTTP/TDX 拉取或写 SQLite；返回晚于 `date` 的未来 K 线 | `mode: "live" \| "replay"` / `historical_minute_unavailable` |
| `K_UP` / `F_SAVE` | 前复权日 K 独立写入 `hub_kline_daily` | 将前复权价格写入未复权事实表 `hub_daily_bars` 污染 `focus.rolling.v1` | `adjust: "qfq"` / `days: 320` (max `640`) |
| `S_UI` | 交易时段追加 `SealPoint`；盘后首次允许保留 1 个收盘点（用 `quote_time`） | 收盘后重复点击「强刷」把 `21:18` 等盘后本地时钟写进盘中封单轨迹 | `phase == "closed"` guard |

## 2. 数据流图

```mermaid
flowchart LR
    TX_M[腾讯分时/前复权日K] -->|主源| FO_K[provider/failover.go]
    TDX_K[TDX 0x0537 / 0x052D] -->|备源| FO_K
    FO_K -->|MinutePoint / KlineBar| COL_K[engine/collector.go]
    COL_K -->|320日持久化| DB_KL[(SQLite hub_kline_daily)]
    DB_KL -->|复盘/缓存只读| API_K[api/router.go]
    COL_K -->|实时分时/日K| API_K
    API_K -->|IntradayMinuteResp / DailyKlineResp| UI_FM[FocusMonitor 三态图表]
    EM_A[东财异动 3/4字段] -->|可读格式化| HOT_A[HotStore Alerts] --> UI_AL[AlertsRail]
```

## 3. 编号技术裁定与接口契约

### 决策 D1（Go 模型、Provider 与 `hub_kline_daily` 持久化）
- **裁定**：
  - 新增 `server-go/internal/model/kline.go` 定义 `MinutePoint`、`IntradayMinuteResp`、`KlineBar`、`DailyKlineResp`（零运行时依赖）。
  - 在 `server-go/internal/provider/provider.go` 新增可选能力接口 `ChartDataProvider`（`FetchMinute(ctx, code string) ([]model.MinutePoint, float64, string, error)`、`FetchDailyKline(ctx, code string, days int, adjust string) ([]model.KlineBar, string, error)`），分别由 `TencentProvider`（主源：`web.ifzq.gtimg.cn/appstock/app/minute/query` 与 `fqkline/get`）、`TDXProvider`（备源：`0x0537` 分时与 `0x052D` 日 K）及 `FailoverQuoteProvider` 实现（遵循 `HUB_TDX_MODE` 自动 Failover）。
  - 新增 `server-go/internal/store/kline.go` 在 `ColdStore` 中迁移独立表 `hub_kline_daily(code TEXT, trade_date TEXT, adjust TEXT, open REAL, high REAL, low REAL, close REAL, volume_lots INTEGER, amount_yuan REAL, pct_change REAL, source TEXT, updated_at TEXT, PRIMARY KEY(code, trade_date, adjust))`，提供 `UpsertDailyKlines`、`GetDailyKlines(ctx, code, adjust, endDate, limit)`、`CountDailyKlinesByCodes(ctx, codes, adjust)`。
  - 在 `Collector` 中新增 `GetIntradayMinute`、`GetDailyKline`（默认 `320` 日、上限 `640` 日，按 `(code, adjust)` 做短时内存缓存与冷库回落；历史或 `readonly=true` 严禁发外网与写库）、`BackfillFocusKlines(ctx, targetDays=320)`（为重点监控池中冷库不足 `240` 根或落后于最新交易日的标的以温和节流补齐 320 日前复权 K 线，并在 `Scheduler.Run` 热身后与 `ArchivePostMarket` 中调用）。
  - 在 `server-go/internal/api/router.go` 新增鉴权只读端点 `GET /api/v1/market/minute/{code}` 与 `GET /api/v1/market/kline/{code}`。
- **禁止项**：MUST NOT 将前复权日 K 写入 `hub_daily_bars`；历史日期或 `readonly=true` MUST NOT 调用上游或写 SQLite；`store/kline.go` MUST NOT 导入 `provider` 或 `indicators`。

### 决策 D2（盘后封单轨迹防脏点 + 东财异动可读格式化）
- **裁定**：
  - 在 `server-go/internal/store/hot.go:UpdateFocusStockData` 中，优先从 `q.QuoteTime`（`YYYYMMDDHHMMSS`）提取行情自身 `HH:MM:SS` 作为 `SealPoint.Time`；当 `h.phase == "closed"`（盘后休市）且 `len(fs.SealHistory) > 0` 时，更新最新五档与分笔但不再追加重复/盘后脏 `SealPoint`。
  - 在 `server-go/internal/provider/eastmoney.go:FetchIntradayAlerts` 中，补齐 3 字段异动（如 `8201` 火箭发射、`8202` 快速反弹、`8203` 高台跳水、`8204` 加速下跌、`8207/8208` 竞价涨跌等）的涨跌幅解析与易读中文 `Detail` 格式化（如 `涨幅 +9.97% · 现价 10.37`），不再透出原始逗号小数串。
- **禁止项**：盘后强刷 MUST NOT 产生晚于 `15:30` 的伪造轨迹时间点；MUST NOT 破坏已有 4 字段异动的金额与涨幅解析。

### 决策 D3（macOS 客户端三态图表、防竞态与 UI 修复）
- **裁定**：
  - `client-macos/src/types/api.ts` 与 `services/api.ts` 新增 `MinutePoint`、`IntradayMinuteResp`、`KlineBar`、`DailyKlineResp` 及带 `AbortSignal` 的 `getIntradayMinute` / `getDailyKline`。
  - `client-macos/src/utils/format.ts` 新增纯函数 `calcMA(closes, period)`（计算 MA5/MA10/MA20/MA60）与 `formatAlertDetail(detail, amountYuan, pctChange)`（对历史或残留逗号原始串做可读兜底展示）。
  - `client-macos/src/pages/FocusMonitor/index.tsx` 中间主图卡片顶部新增三态切换：`分时`（默认）| `日K` | `封单轨迹`：
    - `分时`：ECharts 双网格（上 68% 价格线 + 黄色 VWAP 均价线 + 昨收基准虚线 + 对称涨跌幅右轴；下 24% 分钟量柱红绿配色；固定 `09:30–11:30 / 13:00–15:00` 交易时间轴）；复盘模式如无分时则明确展示“历史复盘暂未归档分钟分时，可切日K查看”。
    - `日K`：ECharts 双网格（上 68% 红涨绿跌蜡烛图 + MA5/MA10/MA20/MA60；下 24% 成交量柱；`dataZoom` 鼠标滚轮 + 底部滑块，默认视野展示最后 90 根，支持拉远看全部 320 根）；复盘模式传 `date=selectedDate` 严格只显示 `<= selectedDate` 的历史 K 线。
    - `封单轨迹`：保留原有双轴封单金额 + 分时涨幅曲线。
    - 全部图表请求纳入单调递增 `reqSeq` + `AbortController` + `(mode, selectedDate, code)` 校验，杜绝切股/切日串图。
  - 修复 `client-macos/src/styles/app.css` 中 `.focus-layout` 视口约束（`height: 100%; min-height: 0; grid-template-rows: minmax(0, 1fr); overflow: hidden;`）与图表容器弹性收缩，彻底解决底部 `.focus-metrics-bar`（大单主动买/卖/净额/笔数）被裁切问题；在 `AlertsRail.tsx` 接入 `formatAlertDetail`。
- **禁止项**：历史复盘日 K MUST NOT 显示晚于 `selectedDate` 的 K 线；客户端 MUST NOT 修改 `tools/architecture/`。

## 4. 测试矩阵

| 场景 | 层级 | 断言要点 |
|---|---|---|
| K1 分时与 320 日 K 编解码及 Failover | Go provider 单测 | 腾讯分时/前复权日 K mock HTTP 解析；TDX `0x0537`/`0x052D` mock TCP 解析与主源故障自动切换 |
| K2 冷库 `hub_kline_daily`、复盘截断与只读零副作用 | Go store + api 单测 | 320 日 upsert/query、`<= endDate` 截断、复盘与 `readonly=true` 下 provider 调用次数恒为 0、`hub_daily_bars` 不被写入 |
| K3 重点池 1 年日 K 补齐 | Go engine 单测 | 重点池新股自动补齐 320 日，已有 `>=240` 日且最新者跳过零重复请求 |
| P1 盘后封单防脏点与异动格式化 | Go store + provider 单测 | `phase=="closed"` 强刷不追加新 `SealPoint` 且时间取 `quote_time`；东财 `8201` 3 字段解析出正确 `pct_change` 与中文 `detail` |
| U1 客户端三态图表构建与复盘隔离 E2E | TS `tsc` + `vite build` + Chrome CDP | `分时 / 日K / 封单轨迹` 切换无报错，底部 `.focus-metrics-bar` 可见不裁切，原有 6 项复盘隔离 E2E 全通过 |
