# 分时图集合竞价采集、落库复盘与科创板单位修正设计

## 设计确认

| 项目 | 内容 |
| --- | --- |
| 设计版本 | D1 |
| 状态 | 已确认 |
| 对应规格 | [specs/minute-call-auction/spec.md](specs/minute-call-auction/spec.md) |
| 确认范围 | 东财 `trends2(iscr=1)` 早盘+尾盘竞价接入、自有 `hub_intraday_minutes` 落库与复盘读取、科创板（688/689）分时/快照股转手修正、前端分时图分区与「含竞价」开关 |
| 用户确认依据 | 2026-12-27 当前会话（`d32a0a92-0ac2-4c6d-8d5c-df7c0095a9cf`）用户提问确认早盘与尾盘集合竞价导入，并在审阅 3 项具体落地方案后明确回复「执行」。 |

## 范围与非目标

- 仅实现已确认的三项内容：早/尾盘集合竞价分时采集与融合、自有竞价轨迹与盘后分时入库复盘、科创板分时/快照单位修正及分时图分区展示。
- **最小实现约束**：不新增独立定时进程、不引入新的付费数据源、不在只读/历史复盘 GET 请求中触发上游请求或数据库写入、不改动既有必填 API 字段或荐股逻辑。

## 业务流程图

```mermaid
flowchart LR
    B_LIVE[B_LIVE 盘中 09:15-09:29 / 14:57-15:00 L3 轮询] --> B_CAP[B_CAP 捕获焦点股竞价分钟点]
    B_CAP --> B_SAVE[B_SAVE 写入 HotStore 与 hub_intraday_minutes]

    B_REQ[B_REQ 客户端请求 /api/v1/market/minute/code] --> B_MODE{B_MODE 历史复盘或 readonly?}
    B_MODE -->|历史复盘| B_COLD[B_COLD 仅查 hub_intraday_minutes]
    B_COLD -->|有归档| B_RET_OK[B_RET_OK 返回复盘分时]
    B_COLD -->|无归档| B_RET_MISS[B_RET_MISS 返回 historical_minute_unavailable]
    B_MODE -->|实时请求| B_EM{B_EM 东财 trends2 iscr=1 成功?}
    B_EM -->|是| B_MERGE[B_MERGE 叠加自有竞价点并标注 phase]
    B_EM -->|否| B_FALL[B_FALL 降级腾讯含科创板单位修正 / TDX]
    B_FALL --> B_MERGE
    B_MERGE --> B_UI[B_UI FocusMonitor 分区渲染早盘/连续/尾盘竞价]
```

## 数据流图

```mermaid
flowchart LR
    D_EM[D_EM EastMoney trends2 iscr=1] -->|09:15-15:00 256分钟| D_COL[D_COL Collector.GetIntradayMinute]
    D_TX[D_TX Tencent IFZQ + TDX] -->|09:30-15:00 股转手归一| D_COL
    D_QT[D_QT L3 实时快照 RefreshFocusBooks] -->|09:15-09:29 / 14:57-15:00| D_HOT[D_HOT HotStore.auctionMinutes]
    D_HOT -->|定期落库| D_DB[(D_DB SQLite hub_intraday_minutes)]
    D_COL -->|只读合并自有竞价点| D_API[D_API GET /api/v1/market/minute/code]
    D_DB -->|复盘只读查询 / 实时竞价补缺| D_COL
    D_POST[D_POST ArchivePostMarket 15:15] -->|归档焦点股全天分时| D_DB
    D_API -->|IntradayMinuteResp| D_FE[D_FE FocusMonitor 分时图 + 含竞价开关]
```

## 补充视图

### 持久化实体关系图（ER 图）

新增表 `hub_intraday_minutes` 归属 `server-go/internal/store`（满足 `tools/architecture/manifest.json` 的 `hub_*` 写表约束）：

```mermaid
erDiagram
    hub_intraday_minutes {
        TEXT trade_date PK "交易日 YYYY-MM-DD"
        TEXT stock_code PK "6位股票代码"
        TEXT minute_time PK "HH:MM (09:15..15:00)"
        REAL price "该分钟最新价或虚拟匹配价"
        REAL avg_price "累计成交均价（虚拟竞价无成交为0）"
        INTEGER volume_lots "本分钟成交手数（虚拟竞价为0）"
        REAL amount_yuan "本分钟成交额元"
        TEXT phase "open_auction | continuous | close_auction"
        TEXT source "eastmoney | tencent | tdx | live_quote"
        TEXT updated_at "RFC3339 更新时间"
    }
```

## 节点不变量表

| 图节点／边 | 允许条件 | 禁止行为 | 错误码或状态 |
| --- | --- | --- | --- |
| `B_MODE` / `B_COLD` | `tradeDate != liveDate` 或 `readonly=true` 时仅查内存缓存或 SQLite | MUST NOT 触发任何上游 HTTP/TCP 请求，MUST NOT 执行 SQLite 写入 | 缺历史归档返回 `200` + `available:false, missing_reason:"historical_minute_unavailable"`；实时 `readonly` 未命中返回 `readonly_cache_miss` |
| `D_EM` (`EastMoneyProvider.FetchMinute`) | 独立 `minuteBreaker` 熔断器；`09:15–09:25` 无实际成交时 `avg_price=0, volume_lots=0` | MUST NOT 与 `eastmoney_hub` 共用熔断器；MUST NOT 把 `preClose` 当成虚拟竞价成交均价 | 熔断开启返回 `ErrCircuitOpen` 并交由 `Collector` 降级 |
| `D_TX` (`TencentProvider`) | 通过 `amount / (vol * price) < 10`（或 `688`/`689` 前缀）识别股单位并累计折算为手，均价用 `amount / shares` | MUST NOT 把科创板 `Bids`/`Asks` 手数再次除以 100；MUST NOT 对主板按股除 100 | 均价误差 `< 0.5%`，手数与东财/交易所一致 |
| `D_COL` (`mergeMinutePoints`) | 按 `HH:MM` 升序合并，截断 `> 15:00` 盘后固定价行；标注 `MinutePhase(time)` | MUST NOT 在同一分钟产生重复点；MUST NOT 用 `live_quote` 覆盖东财已有的真实成交分钟 | `points` 时间严格递增且仅含 `09:15..15:00` |
| `D_FE` (`FocusMonitor`) | 默认 `includeAuction=true` 渲染 `09:15–15:00` 并分区标示；关闭后切回 `09:30–15:00` | MUST NOT 在 `09:15–09:25` 未成交时绘制 `0` 值均价折线；MUST NOT 破坏已有复盘隔离行为 | 控制台 0 报错；`verify_replay_isolation.mjs` 全通过 |

## 技术决策（编号裁定）

### D1. 东财 `trends2(iscr=1)` 优先 + 独立熔断 + 腾讯/TDX 降级
- **裁定**：在 `server-go/internal/provider/eastmoney.go:FetchMinute` 实现带独立 `minuteBreaker` 的 `trends2?iscr=1` 拉取；在 `server-go/internal/engine/collector.go:GetIntradayMinute` 通过新增可选字段 `Collector.AuctionMinutes`（在 `cmd/server/main.go` 绑定 `emProv`）优先拉取含竞价分时，失败时降级至既有 `chartProvider()`（腾讯→TDX），最后按分钟补入自有记录的竞价点。
- **标识符**：`provider/eastmoney.go:FetchMinute,minuteBreaker`、`engine/collector.go:AuctionMinutes,GetIntradayMinute,mergeMinutePoints`、`model/kline.go:MinutePhase,MinutePoint.Phase`。
- **禁止**：MUST NOT 复用 `eastmoney_hub` 的 `breaker`（避免板块接口 EOF 熔断连带阻断分时）；MUST NOT 在 `GET` 处理器里写库。
- **对应**：`B_EM`、`B_FALL`、`B_MERGE` / 场景 S1、S2。

### D2. 腾讯科创板（688/689）股转手单位归一
- **裁定**：在 `server-go/internal/provider/tencent.go` 新增 `isShareVolume(code, price, vol, amountYuan)`，在 `parseTencentMinuteJSON` 按累计手数差值换算 `VolumeLots` 并用 `cumAmount / cumShares` 算 `AvgPrice`；在 `parseTencentBody` 仅对 `VolumeLots`/`OuterVolLots`/`InnerVolLots` 执行股转手（不动 `Bids`/`Asks`）。
- **标识符**：`provider/tencent.go:isShareVolume,parseTencentMinuteJSON,parseTencentBody`。
- **禁止**：MUST NOT 修改 `Bids`/`Asks` 的 `VolumeLots`；MUST NOT 更改主板/创业板/北交所的手数口径。
- **对应**：`D_TX` / 场景 S3。

### D3. 自有竞价分钟落库与历史复盘只读复用
- **裁定**：在 `server-go/internal/store/kline.go` 新增 `hub_intraday_minutes` 表与 `UpsertIntradayMinutes`/`GetIntradayMinutes`（沿用 `tools/architecture/manifest.json` 的 `hub_*` 归属不变式：仅 `internal/store` 写表）；`HotStore.RecordAuctionMinutes` 在 `09:15–09:29` 和 `14:57–15:00` 记录焦点股分钟点并由 `RefreshFocusBooks` 按既有 `archiveDue` 节奏落库；`ArchivePostMarket` 盘后归档焦点股全天分时；历史复盘 `GetIntradayMinute` 优先读 `hub_intraday_minutes`，缺数仍返回 `historical_minute_unavailable`。
- **标识符**：`store/kline.go:UpsertIntradayMinutes,GetIntradayMinutes`、`store/hot.go:RecordAuctionMinutes,AuctionMinutePoints`、`engine/collector.go:RefreshFocusBooks,ArchivePostMarket`、表 `hub_intraday_minutes`。
- **禁止**：MUST NOT 在 `historical` 或 `readonly=true` 路径访问上游接口或写库。
- **对应**：`B_CAP`、`B_SAVE`、`B_COLD` / 场景 S4。

### D4. FocusMonitor 分时图三阶段分区与开关
- **裁定**：在 `client-macos/src/pages/FocusMonitor/index.tsx` 引入 ECharts `MarkAreaComponent`，提供默认开启的「含竞价」切换开关；开启时横轴为 `09:15–11:30` + `13:01–15:00`（256 槽），以浅金色 `markArea` 与虚线区分「早盘竞价 (`09:15–09:29`)」「连续竞价 (`09:30–14:56`)」「尾盘竞价 (`14:57–15:00`)」，Tooltip 标注阶段名称与成交额，兼容实盘尾点叠绘。
- **标识符**：`client-macos/src/pages/FocusMonitor/index.tsx:MINUTE_SLOTS_FULL,MINUTE_SLOTS_REGULAR,includeAuction`、`client-macos/src/types/api.ts:MinutePoint.phase`。
- **禁止**：MUST NOT 删除或修改 `ts.MinutePoint` 既有必填属性。
- **对应**：`B_UI`、`D_FE` / 场景 S5。

## 测试矩阵

| 场景 | 层级 | 断言要点 |
| --- | --- | --- |
| S1 东财 `trends2(iscr=1)` 解析与独立熔断 | Go 单测 (`provider`) | 正确解析 `09:15–15:00` 256 槽、`09:15–09:25` 无成交 `AvgPrice=0`、`09:26` 成交带真实 `AvgPrice`、`Phase` 准确；`eastmoney_hub` 熔断时 `FetchMinute` 仍正常 |
| S2 降级与自有竞价点融合 | Go 单测 (`engine`/`api`) | 东财失败时降级腾讯并将 `HotStore`/`SQLite` 捕获的 `09:15–09:29` 与 `14:57–15:00` 合并返回，无重复时间点 |
| S3 科创板股转手单位修正 | Go 单测 (`provider`) | `688835` 腾讯分时 `AvgPrice` 约 `265.00`（非 `2.65`）、手数约 `167`（非 `16659`）；实时快照 `VolumeLots/Outer/Inner` 转手而 `Bids/Asks` 保持原手数；主板 `000001` 与北交所 `920309` 口径不变 |
| S4 竞价落库与历史复盘只读隔离 | Go 单测 (`store`/`api`) | `RecordAuctionMinutes` 仅记录 `09:15–09:29` 与 `14:57–15:00`；`hub_intraday_minutes` 写入后历史复盘返回 `available:true, mode:"replay"` 且 0 上游调用；无归档日仍返回 `historical_minute_unavailable` |
| S5 前端分时图三阶段渲染与开关 | 浏览器 E2E + 真机实连 | 分时图展示「含竞价」开关与 `09:15–15:00` 区间，可切换纯连续竞价；真数据实测科创板 `688835` 显示早盘竞价、尾盘竞价且均价 `~265` 正确，0 报错 |

## 未决问题

无。
