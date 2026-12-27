## Why

1. 当前龙虎榜仅展示了资金汇总与机构买卖家数，已入库的买五/卖五营业部席位明细、席位净买额、知名游资单股净买额及营业部历史战绩尚未透出到桌面客户端。
2. 此前新增的集合竞价、龙虎榜与板块联动以全屏悬浮覆盖层（`InsightDesk`）挂载在旧页面的页头按钮后，造成导航割裂、`板块` 与 `板块联动` 重复、全局命令面板无法检索。
3. 短线交易需要「席位追踪」能力：关注特定营业部或知名游资、编辑自定义备注、查看其每日操作流水与次日表现，并在收盘后自动更新。

## What Changes

- **龙虎榜买五/卖五席位明细**：在服务端 `server_insights.py` 中合并 `dragon-tiger-stock-institution` 与 `dragon-tiger-department-history`（精准按 `range_days=1 -> rank_type=0`、`range_days=3 -> rank_type=1` 对齐）以及 `dragon-tiger-list(hot_money)` 单股净买额，发布 `buy_seats`、`sell_seats`、`org_buy`、`org_sell`、`trader_details`、`seats_ready` 字段；并在每日盘后 `collect()` 自动补采。
- **席位追踪与关注持久化**：新增 `seats` 日切片视图（含活跃营业部 + 68 个知名游资分组、经典战绩、按交易日分组的操作流水、复权次日涨跌幅及同车席位）；在 Go SQLite 新增 `hub_followed_seats` 表和 `/api/v1/seats/followed` 增删改查接口，收盘调度把已关注营业部 ID 传给采集进程优先刷新。
- **入口信息架构重构**：彻底移除 `InsightDesk` 全屏覆盖层；左侧主导航重构为 7 个一级工作台（`总览 ⌘1` / `竞价 ⌘2` / `情绪 ⌘3` / `板块 ⌘4` / `焦点 ⌘5` / `龙虎 ⌘6` / `荐股 ⌘7` + `设置 ⌘,`）；`板块` 页内融合「板块联动 | 资金流排行」；`龙虎` 页内提供「每日榜单 | 席位追踪」双 Tab；右侧异动雷达提供「盘中 | 竞价」清爽切换；`⌘K` 支持检索全部工作台及营业部/游资。
- **非目标**：不虚构单个营业部的买入/卖出拆分数（仅展示同花顺原始净买额）；不拆分多席位「机构专用（THS59）」的单席位金额；不引入新的外部付费数据源或自动交易功能；不修改荐股模型算法。

## Capabilities

### New Capabilities

- `seat-tracking-nav`: 龙虎榜买五/卖五营业部明细、营业部与知名游资双视角席位追踪、关注列表服务端持久化及 7 入口主导航重构。

### Modified Capabilities

无（对既有 `hithink-desk` 视图与 `WorkbenchId` 公共契约保持向后兼容）。

## Impact

- Python：`server_insights.py`、`tests/test_server_insights.py`
- Go：`server-go/internal/model/seats.go`、`server-go/internal/store/sqlite.go`、`server-go/internal/store/insights.go`、`server-go/internal/api/insights.go`、`server-go/internal/api/router.go`、`server-go/internal/scheduler/insights.go`、`server-go/internal/api/insights_test.go`
- Mac 客户端：`client-macos/src/types/api.ts`、`services/api.ts`、`context/HubContext.tsx`、`App.tsx`、`components/NavRail.tsx`、`components/AlertsRail.tsx`、`components/CommandPalette.tsx`、`components/InsightDesk.tsx`、`components/InsightDesk.css`、`pages/Sectors/index.tsx`、`pages/Sentiment/index.tsx`、`pages/FocusMonitor/index.tsx`、`scripts/verify_replay_isolation.mjs`
- 设计入口：[design.md](design.md)
