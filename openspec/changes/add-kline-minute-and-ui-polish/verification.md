# 验收记录 · v0.3.1 标准分时图、320 日 K 线、重点池补齐与 UI 修复

> 骨架建于设计阶段，实现与实测证据待双路集成后补齐。

| OpenSpec 需求／场景 | 图文件与节点／路径 | 预期实现锚点 | 测试证据与结果 |
| --- | --- | --- | --- |
| K1 实时拉取与历史只读截断 | [design.md](design.md) `M_REQ / K_REQ` | `server-go/internal/model/kline.go`, `provider/{tencent,tdx,failover}.go`, `store/kline.go`, `api/router.go` | 待验收 |
| K2 重点池一年日 K 自动补齐 | [design.md](design.md) `F_POOL -> F_BF -> F_SAVE` | `server-go/internal/engine/collector.go:BackfillFocusKlines`, `scheduler/scheduler.go` | 待验收 |
| K3 客户端三态切换与防竞态 | [design.md](design.md) `U_SEL -> U_TAB` | `client-macos/src/pages/FocusMonitor/index.tsx`, `services/api.ts`, `utils/format.ts` | 待验收 |
| P1 盘后封单轨迹防脏点 | [design.md](design.md) `S_UI` | `server-go/internal/store/hot.go:UpdateFocusStockData` | 待验收 |
| P2 异动格式化与底栏防裁切 | [design.md](design.md) `EM_A -> UI_AL` | `server-go/internal/provider/eastmoney.go:FetchIntradayAlerts`, `AlertsRail.tsx`, `styles/app.css` | 待验收 |
