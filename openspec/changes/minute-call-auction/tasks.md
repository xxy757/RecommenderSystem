## 1. 实现

- [x] 1.1 在 `server-go/internal/model/kline.go` 补充可选字段 `MinutePoint.Phase` 与 `MinutePhase()`；在 `provider/tencent.go` 修正科创板（688/689）分时及实时快照股转手换算（对应 S3 / `D_TX`）。
- [x] 1.2 在 `server-go/internal/provider/eastmoney.go` 实现独立熔断的 `FetchMinute`（`trends2?iscr=1`）；在 `store/kline.go` 新增 `hub_intraday_minutes` 读写方法；在 `store/hot.go` 与 `engine/collector.go` 实现竞价分钟捕获、落库、融合降级、盘后归档与复盘只读读取，并在 `cmd/server/main.go` 注入 `AuctionMinutes`（对应 S1、S2、S4 / `B_CAP`–`B_MERGE`）。
- [x] 1.3 在 `client-macos/src/types/api.ts` 与 `pages/FocusMonitor/index.tsx` 升级分时图横轴、`markArea` 早/尾盘竞价分区、阶段 Tooltip 与「含竞价」开关（对应 S5 / `B_UI`、`D_FE`）。

## 2. 验证

- [x] 2.1 补充并运行 Go 单测（含 `-race`）、架构门禁 `tools/architecture/check.py`、前端构建及 `verify_replay_isolation.mjs` 回归测试（覆盖 S1–S5）。
- [x] 2.2 部署服务端镜像到 `voice-screen`，真数据实连验证高凯技术（`688835`）与天融信（`002212`）早/尾盘竞价分时及均价修复效果，重新打包签名并启动 Mac 客户端，更新 `verification.md`。
