# 实施任务 · v0.3.1 分时图、320 日 K 线、重点池补齐与 UI 修复

## 1. Go 后端（Track A · `stock-5-v031-kline-api`）
- [x] 1.1 新增 `server-go/internal/model/kline.go` 与 `internal/store/kline.go`（`hub_kline_daily` 表与读写/计数方法），接入 `sqlite.go:migrate`。
- [x] 1.2 在 `provider/{provider.go,tencent.go,tdx_codec.go,tdx.go,failover.go}` 实现分时图与前复权日 K 线拉取（腾讯主源 + TDX `0x0537`/`0x052D` 备源 Failover），并修复 `eastmoney.go:FetchIntradayAlerts` 3 字段解析与可读文案格式化。
- [x] 1.3 修复 `store/hot.go:UpdateFocusStockData` 盘后防脏点；在 `engine/collector.go` 与 `scheduler/scheduler.go` 实现 `GetIntradayMinute`、`GetDailyKline` 与 `BackfillFocusKlines(320)`；在 `api/router.go` 暴露 `GET /api/v1/market/minute/{code}` 与 `GET /api/v1/market/kline/{code}`，补齐单测。

## 2. macOS 客户端（Track B · `stock-5-v031-ui-kline`）
- [x] 2.1 更新 `client-macos/src/{types/api.ts,services/api.ts,utils/format.ts}`，新增分时/日 K 类型、带 `AbortSignal` 请求、`calcMA` 与 `formatAlertDetail`。
- [x] 2.2 升级 `client-macos/src/pages/FocusMonitor/index.tsx` 实现 `分时（默认）| 日K（320日/默认显90日/MA5·10·20·60）| 封单轨迹` 三态切换与防竞态校验。
- [x] 2.3 修复 `client-macos/src/styles/app.css` 底部 `.focus-metrics-bar` 裁切及 `AlertsRail.tsx` 异动文案展示，验证 `npm run build` 与真 Chrome CDP 7/7 复盘隔离与布局 E2E。

## 3. 集成、门禁升级、部署与发版（`v0.3.1`）
- [x] 3.1 合并双路分支至 `master`，升级架构门禁至 `2026-12-21.5`（0 违规、0 未登记契约），运行 Go/Python/前端全量校验与 OpenSpec 严格校验。
- [x] 3.2 部署 `v0.3.1` 至 `voice-screen` 并验证实盘分时/320日K/重点池自动补齐，重编译 `StockAdvisor.app` 并更新 `CHANGELOG.md`、打 `v0.3.1` 标签与推送 GitHub。
