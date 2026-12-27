## Why

1. 当前个股分时图主源为腾讯 `minute/query`，仅覆盖 `09:30–15:00` 连续交易时段，缺少 `09:15–09:29` 早盘集合竞价分钟轨迹；`14:57–15:00` 尾盘集合竞价虽有数据但未在图表上区分边界。
2. 盘中虽已高频轮询 L3 快照，但未把 `09:15–09:29` 与 `14:57–15:00` 竞价轨迹落入 SQLite 冷库，既缺乏东财接口波动时的自有兜底，也无法在历史复盘日查看归档分时。
3. 腾讯分时与实时快照接口对科创板（`688xxx`/`689xxx`）返回的成交量单位为「股」而非「手」，导致现有按 `amount / (vol * 100)` 计算的分时均价缩小 100 倍、成交手数放大 100 倍（例如高凯技术 `688835` 现价 `267.68` 显示均价 `2.69`）。

## What Changes

- **接入早盘+尾盘集合竞价分时**：为 `EastMoneyProvider` 新增独立熔断保护的 `FetchMinute`（`trends2?iscr=1`，覆盖 `09:15–15:00` 共 256 分钟，兼容沪/深/创/科创/北交所）；`Collector.GetIntradayMinute` 优先拉取东财 `iscr=1`，异常时自动降级到腾讯/通达信并叠加自有落库的竞价点。
- **盘中自有竞价轨迹与盘后分时归档**：新增 SQLite 表 `hub_intraday_minutes`，在 `RefreshFocusBooks` 中捕获 `09:15–09:29` 与 `14:57–15:00` 焦点股分钟轨迹入内存与冷库；在 `ArchivePostMarket` 盘后归档焦点股完整分时供历史复盘只读查询。
- **修复科创板单位换算 Bug**：在 `tencent.go`（`parseTencentBody` 与 `parseTencentMinuteJSON`）按成交额/量价比例（及 `688`/`689` 前缀）自动识别「股」单位，精准折算为手数与正确均价（保持买一~卖五盘口手数不变）。
- **分时图分区展示**：升级 `FocusMonitor` 分时图横轴支持 `09:15–15:00`（默认开启「含竞价」，可一键切换回纯连续竞价 `09:30–15:00`），用浅色背景带与虚线明确区分「早盘竞价」「连续竞价」「尾盘竞价」，Tooltip 显示阶段标签、均价与成交额。
- **非目标**：不改变 `MinutePoint` / `IntradayMinuteResp` 已有必填契约字段；不在 `GET` 或 `readonly=true` / 历史复盘请求中触发上游拉取或写库副作用；不扩展 15:05–15:30 盘后固定价格交易曲线。

## Capabilities

### New Capabilities

- `minute-call-auction`: 个股分时图早盘与尾盘集合竞价采集、自有竞价轨迹落库复盘、分时分区渲染及科创板成交量/均价单位修正。

### Modified Capabilities

无（对既有 `IntradayMinuteResp` 与 `MinutePoint` 仅追加可选字段 `phase`，保持向后兼容）。

## Impact

- Go：`server-go/internal/model/kline.go`、`provider/tencent.go`、`provider/eastmoney.go`、`store/kline.go`、`store/hot.go`、`engine/collector.go`、`cmd/server/main.go` 及对应单测。
- Mac 客户端：`client-macos/src/types/api.ts`、`pages/FocusMonitor/index.tsx`、`scripts/verify_replay_isolation.mjs`。
- 设计入口：[design.md](design.md)
