# 买五卖五明细、席位追踪与入口重构验收

2026-12-26 · voice-screen · 上海时间。见[设计](design.md)、[行为规格](specs/seat-tracking-nav/spec.md)。

| OpenSpec 需求／场景 | 图文件与节点／路径 | 预期与实际实现锚点 | 测试证据与结果 |
| --- | --- | --- | --- |
| S1 席位净额精准对齐与机构汇总 | [design.md](design.md) `B_SEAT_FETCH`/`D_PROJ` | `server_insights.py:dragon,load_seat_archives,short_seat_name`；`InsightDesk.tsx:SeatListSide,BoardInfo` | `pytest tests/test_server_insights.py`（19 passed）覆盖 `range_days=1->0`/`3->1`、`both` 做T标记、`THS59` 不拆单行净额。线上 `2026-12-25.dragon.gz` 80 条记录中 77 条（全部 1/3 日榜）含完整买五/卖五（实测天融信 002212 1日榜/3日榜各 5 买 5 卖精准区分）。 |
| S2 历史复盘防未来函数 | [design.md](design.md) `D_PROJ`/`D_API` | `server_insights.py:seats_view,load_return_index`；`api/insights.go:handleInsights` | `test_seats_view_no_lookahead_and_hot_money_returns` 验证 `read_only` DuckDB 投影严格截断至目标日且同股多榜期净额不重复累加；Go `TestInsightReadIsolated` 验证未鉴权 401、未来日期 400、历史缺日不回退实时。线上共发布 20 个交易日（`2026-11-30`–`2026-12-25`）切片共 3.7 MB，12/25 含 277 家营业部 + 68 个知名游资。 |
| S3 盘后自动采集优先刷新关注席位 | [design.md](design.md) `D_SCHED`/`D_COLL` | `scheduler/insights.go:syncInsights`；`store/insights.go:RequestInsights`；`server_insights.py:fetch_seat_details,collect` | `TestInsightCloseJobIncludesFollowedDeptSeats` 验证收盘任务仅透传已关注 `dept` 席位；`test_fetch_seat_details_prioritizes_followed_and_republishes` 验证优先补采已关注营业部、跳过 `THS59`/`hm:*` 与已存档经典战绩并原子发布。周六尚未经历下一个自然交易日收盘自动触发。 |
| S4 关注席位服务端持久化与校验 | [design.md](design.md) `D_SQL`/`D_API` | `model/seats.go:FollowedSeat`；`store/sqlite.go:GetFollowedSeats,UpsertFollowedSeat,DeleteFollowedSeat`；`api/insights.go:handleFollowedSeats*`；`api/auth.go:CORSMiddleware` | `TestFollowedSeatsCRUD` 覆盖 401/400/200、CORS `OPTIONS` 放行 `PUT`、备注更新保留名称与删除；生产实连通过浏览器保存与读取临时备注并在焦点龙虎榜跨页一致显示，随后清理测试数据。 |
| S5 7 入口主导航与页内融合 | [design.md](design.md) `B_USER`/`B_VIEW` | `types/api.ts:NavWorkbenchId`、`NavRail.tsx`、`App.tsx`、`Sectors/index.tsx`、`AlertsRail.tsx`、`CommandPalette.tsx`、`Sentiment/index.tsx`、`FocusMonitor/index.tsx` | `tools/architecture/check.py` 退出码 0（`violations=0, debt=16`）；`verify_replay_isolation.mjs` 9/9 组全通过；生产实连确认 7 入口直达、板块页内切换「板块联动/主力资金流」、异动雷达「盘中/竞价」、`⌘K` 搜工作台与席位、1280×800 零横向溢出。 |
| S6 榜单、席位追踪与个股 L3 闭环 | [design.md](design.md) `B_DRAG`/`B_TRACK`/`B_FOCUS` | `InsightDesk.tsx:DragonWorkbench,DragonBoardView,SeatTrackerView,StockBoard`；`HubContext.tsx` | 浏览器 E2E 与生产实连均走通：每日榜单买五/卖五 → 点击席位跳席位追踪 → 编辑保存备注 → 切换知名游资 → 点击每日操作流水跳焦点 L3 → 个股龙虎榜页签展示买五/卖五，0 控制台报错；视觉检查发现并修复了操作流水 `次日` 列对齐偏移与 `席位净额` 列头偏移。 |

## 查看界面（真实生产数据实连截图）

在 Mac 上以 Chrome 连接生产隧道（`127.0.0.1:8080`）采集真实 `2026-12-25` 线上数据（`1440×900` 及 `1280×800`）：

- 龙虎榜每日榜单 · 天融信买五卖五（本地留存）
- 席位追踪 · 开源证券西安西大街每日操作（本地留存）
- 焦点个股详情 · 龙虎榜买五卖五与备注跨页一致（本地留存）
- 板块工作台 · 页内双 Tab 融合（本地留存）
- 集合竞价一级入口 · 1280×800 窄屏实测（本地留存）

## 上线状态与边界说明

- **服务端镜像**：`svc-hub:seats-1226` / `svc-hub:latest`，运行进程与本机产物 `deploy/bin/svc-hub` SHA-256 均为 `99f48237d053fb7f88faa45d7255d71b3de1b405d451ef5f70f49d7dc51b1690`；保留上一版回滚镜像 `svc-hub:hithink-1226`（`7236a4b657b7`）；加密卷 `/mnt/svc-vault` 剩余 5.7 GiB，继续沿用只读容器、LUKS2 加密卷、Bearer 鉴权与 SSH 隧道。
- **Mac 客户端**：`client-macos/src-tauri/target/release/bundle/macos/StockAdvisor.app` 重新编译、ad-hoc 签名通过 `codesign --verify --deep --strict` 并已启动。重新签名后若 macOS 弹出钥匙串访问授权，需由用户本机允许读取原有连接凭据。
- **校验结果**：
  - Python：`pytest` 19/19 通过
  - Go：`go vet ./...` 与 `go test -race ./...` 全量通过
  - 架构门禁：`tools/architecture/check.py` `exit=0`（`violations=0`）
  - OpenSpec：`openspec validate "dragon-seats-and-nav" --strict --no-interactive` 通过（Mermaid 图已在 Markdown 审校，未独立运行 headless Mermaid 渲染器）
  - 浏览器 E2E：`verify_replay_isolation.mjs` 9/9 通过；生产实连 7 项检查 0 报错
- **未覆盖 / 待观察**：今天为周六，下一自然交易日收盘后（15:30 起）需观察自动任务采集当日 `stock-institution` 与已关注席位流水的实际耗时及同花顺日配额消耗；12 月 24 日及更早历史日期的个股买五/卖五未补采，前端已明确提示仅含资金汇总。
