# 验收记录 · v0.3.1 标准分时图、320 日 K 线、重点池补齐与 UI 修复

> 验收日期：2026-12-21 · 架构门禁版本：`2026-12-21.5` · 发布标签：`v0.3.1`

| OpenSpec 需求／场景 | 图文件与节点／路径 | 实现文件与符号 | 测试证据与结果 |
| --- | --- | --- | --- |
| K1 实时拉取与历史只读截断 | [design.md](design.md) `M_REQ / K_REQ` | `server-go/internal/model/kline.go`, `provider/{tencent,tdx,failover}.go`, `store/kline.go`, `api/router.go` | `provider/kline_provider_test.go`, `store/kline_test.go`, `api/kline_test.go` 全部通过（覆盖腾讯/TDX Failover、320 日读写、`<= date` 截断与 `readonly=true` 零副作用）；实测腾讯主源与 TDX `0x0537`/`0x052D` 备源在 `002583`/`000001`/`600519` 上价格与 VWAP 均价逐分一致 |
| K2 重点池一年日 K 自动补齐 | [design.md](design.md) `F_POOL -> F_BF -> F_SAVE` | `server-go/internal/engine/collector.go:BackfillFocusKlines`, `scheduler/scheduler.go` | `engine` 单测与线上 `voice-screen` 启动热身实测通过（增量补齐 320 日前复权写入 `hub_kline_daily`，已满足 240 日跳过，不改写 `hub_daily_bars`） |
| K3 客户端三态切换与防竞态 | [design.md](design.md) `U_SEL -> U_TAB` | `client-macos/src/pages/FocusMonitor/index.tsx`, `services/api.ts`, `utils/format.ts` | `tsc --noEmit && vite build` 通过；真 Chrome CDP `verify_replay_isolation.mjs` **7/7** 场景通过（含三态切换与复盘隔离） |
| P1 盘后封单轨迹防脏点 | [design.md](design.md) `S_UI` | `server-go/internal/store/hot.go:UpdateFocusStockData` | `store/kline_test.go` 盘后防脏点单测通过（`phase=="closed"` 多次强刷不追加盘后时间点，优先使用 `quote_time`） |
| P2 异动格式化与底栏防裁切 | [design.md](design.md) `EM_A -> UI_AL` | `server-go/internal/provider/eastmoney.go:FetchIntradayAlerts`, `AlertsRail.tsx`, `styles/app.css` | `provider_test.go` 东财 3/4 字段格式化单测通过；真 Chrome CDP 在 `1280×800` / `1440×900` / `1440×1000` 均验证 `.focus-metrics-bar` 严格位于父容器内不裁切 |
