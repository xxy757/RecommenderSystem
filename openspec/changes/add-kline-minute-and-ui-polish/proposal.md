# 变更提案 · 标准分时图、320 日前复权日 K 线、重点池一年日线补齐与客户端 UI 修复（v0.3.1）

## Why

1. **看盘图表补齐**：当前涨停焦点工作台中间区域仅展示双轴「买一封单金额 + 分时涨幅」实时采样轨迹，收盘后或服务重启后仅有少量采样点，缺少 A 股看盘刚需的**标准当日分时图（价格 + VWAP 均价 + 昨收基准 + 分钟成交量）**与**标准前复权日 K 线（320 个交易日、默认视野近 90 天、MA5/10/20/60 + 量能柱）**。
2. **重点监控池 1 年日 K 持久化**：涨停股、炸板股与交易日内累计涨幅达标进入滚动重点池的标的，需要自动拉取并沉淀约 1 年（320 交易日）日 K 线至冷库，确保盘中切股与历史复盘秒开且不泄漏未来 K 线。
3. **实盘截图发现的 3 处缺陷**：
   - 收盘后手动点击「强刷」会将盘后时钟时间（如 `21:18:27`）追加到盘中封单轨迹中；
   - 涨停焦点底部四格统计栏（大单主动买/卖/净额/笔数）在标准窗口高度下被容器裁切；
   - 右侧异动雷达对东财 3 字段异动（如 `8201` 火箭发射）直接透出原始逗号小数字符串且涨幅显示 `0.00%`。

## What Changes

- **Go 后端**：新增 `internal/model/kline.go`、`internal/store/kline.go`（独立表 `hub_kline_daily`，绝不污染未复权 `hub_daily_bars`）、腾讯分时/前复权日 K 与 TDX `0x0537`/`0x052D` 备源 Failover、`Collector.BackfillFocusKlines` 重点池一年日线自动补齐、`GET /api/v1/market/minute/{code}` 与 `GET /api/v1/market/kline/{code}`（复盘与 `readonly=true` 零副作用且严格 `<= date` 截断）；修复 `HotStore` 盘后不追加脏封单点及 `EastMoneyProvider.FetchIntradayAlerts` 3 字段解析与可读文案格式化。
- **macOS 客户端**：在 `FocusMonitor` 卡片新增 `分时（默认） | 日K | 封单轨迹` 三切换 Tab（ECharts 标准分时与前复权日 K + MA5/10/20/60 + 滚轮缩放默认近 90 天 + `reqSeq`/`AbortController` 防竞态），修复 `.focus-layout` 底部统计栏裁切与 `AlertsRail` 异动明细兜底格式化。

### 明确不做

- 不改动 `hub_daily_bars` 未复权事实表结构及 `focus.rolling.v1` 滚动规则计算。
- 不改动本地真实生产库 `data/stock_advisor.db`、已训练模型或 `.env`。
- 不实现周 K/月 K、技术指标 MACD/KDJ 或 XUE-20/29。

## Capabilities

### New Capabilities

- `intraday-minute-and-daily-kline`：当日分时图、320 日前复权日 K 线、重点池 1 年日线持久化与三态图表切换。
- `focus-ui-and-alert-polish`：盘后封单轨迹防脏点、底部统计栏防裁切与异动雷达可读格式化。

### Modified Capabilities

- 无。

## Impact

- Go：`server-go/internal/model/kline.go`、`internal/provider/{provider.go,tencent.go,tdx_codec.go,tdx.go,failover.go,eastmoney.go}`、`internal/store/{kline.go,sqlite.go,hot.go}`、`internal/engine/collector.go`、`internal/scheduler/scheduler.go`、`internal/api/router.go`。
- Client：`client-macos/src/{types/api.ts,services/api.ts,utils/format.ts,pages/FocusMonitor/index.tsx,components/AlertsRail.tsx,styles/app.css}`。
- 设计入口：[design.md](design.md)。
