# 分时图集合竞价与科创板单位修正验收

2026-12-27 · voice-screen · 上海时间。见[设计](design.md)、[行为规格](specs/minute-call-auction/spec.md)。

| OpenSpec 需求／场景 | 图文件与节点／路径 | 预期与实际实现锚点 | 测试证据与结果 |
| --- | --- | --- | --- |
| S1 东财含竞价分时优先与独立熔断 | [design.md](design.md) `B_EM`/`D_EM` | `provider/eastmoney.go:FetchMinute,minuteBreaker`；`cmd/server/main.go` | `TestEastMoneyFetchMinuteWithCallAuctionAndIsolatedBreaker` 通过（`eastmoney_hub` 熔断时 `FetchMinute` 仍正常）。线上实测 `688835`/`002212`/`920309` 均返回 256 个分钟点（早盘竞价 15 点 `09:15–09:29` + 尾盘竞价 4 点 `14:57–15:00`）。 |
| S2 东财异常降级与自有竞价点融合 | [design.md](design.md) `B_FALL`/`B_MERGE` | `engine/collector.go:GetIntradayMinute,mergeMinutePoints,fetchLiveMinuteUpstream` | `TestMinuteAuctionCaptureFallbackMergeAndReplayArchive` 验证东财失败后降级腾讯并合并 `HotStore`/`SQLite` 自采 `09:15`/`09:25`/`14:58` 竞价点，无重复槽。 |
| S3 科创板分时与快照股转手单位修正 | [design.md](design.md) `D_TX` | `provider/tencent.go:isShareVolume,sharesToLots,parseTencentMinuteJSON,parseTencentBody` | `TestTencentStarBoardShareToLotNormalization` 通过。线上实测高凯技术 `688835` `13:10` 均价 `268.82`、成交量 `67 手`（原为 `2.69` / `6,674 手`）；实时快照总成交量 `17,416 手`、买一维持 `3 手` 不被误缩。 |
| S4 自有竞价落库与历史复盘只读隔离 | [design.md](design.md) `B_CAP`/`B_COLD`/`D_DB` | `store/kline.go:UpsertIntradayMinutes,GetIntradayMinutes,GetPrevCloseForDate`；`store/hot.go:RecordAuctionMinutes,AuctionMinutePoints`；`engine/collector.go:RefreshFocusBooks,ArchiveFocusMinutes` | `TestMinuteAuctionCaptureFallbackMergeAndReplayArchive` 验证 `RecordAuctionMinutes` 仅记录竞价窗口且历史复盘 `readonly=true` 零上游调用、零写库；无归档日仍返回 `historical_minute_unavailable`。 |
| S5 分时图三阶段分区与含竞价开关 | [design.md](design.md) `B_UI`/`D_FE` | `types/api.ts:MinutePoint`；`pages/FocusMonitor/index.tsx` | `verify_replay_isolation.mjs` 9/9 通过；生产实连验证日间/夜间双主题高凯技术 `688835` 分时图、「含竞价 09:15–15:00」↔「仅连续 09:30–15:00」切换及早盘/连续 Tooltip，0 控制台报错。 |

## 查看界面（真实生产数据实连截图）

- 高凯技术 688835 日间版 · 含竞价分区与修正后 13:10 均价 Tooltip（本地留存）
- 高凯技术 688835 · 早盘集合竞价区间 Tooltip（本地留存）
- 高凯技术 688835 夜间版 · 含竞价分区（本地留存）

## 上线状态与边界说明

- **服务端镜像**：`svc-hub:auction-min-1227` / `svc-hub:latest`，运行二进制与本机 `deploy/bin/svc-hub` SHA-256 均为 `78fca0a2c9869a1d008885fb081f79daa06320bfd05f5e6b82d38c4d59e9e943`（保留上一版镜像 `svc-hub:seats-1226`）。
- **Mac 客户端**：`client-macos/src-tauri/target/release/bundle/macos/StockAdvisor.app` 重新编译、ad-hoc 签名通过 `codesign --verify --deep --strict` 并已重启运行。
- **未覆盖 / 待观察**：当前为周末非交易时段，盘中 `09:15–09:29` 实时 `RefreshFocusBooks` 捕获自有竞价点与 `15:15` `ArchiveFocusMinutes` 全焦点池分时归档将在下一个自然交易日生效并自动沉淀到 `hub_intraday_minutes` 供后续复盘；此前的历史日期若未归档分钟线，复盘页仍按原规格提示无分钟归档。
