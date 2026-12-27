# 龙虎榜席位明细、席位追踪与入口重构设计

## 设计确认

| 项目 | 内容 |
| --- | --- |
| 设计版本 | D1 |
| 状态 | 已确认 |
| 对应规格 | [specs/seat-tracking-nav/spec.md](specs/seat-tracking-nav/spec.md) |
| 确认范围 | 7 个一级主导航入口布局、板块页内双 Tab 融合、龙虎榜买五/卖五席位明细口径、营业部+知名游资双视角席位追踪及服务器 SQLite 关注持久化 |
| 用户确认依据 | 2026-12-26 当前会话（`d32a0a92-0ac2-4c6d-8d5c-df7c0095a9cf`）用户明确要求完成买五卖五明细、重构入口并加入席位追踪，并通过交互问卷确认：①「7 个独立一级入口（总览/竞价/情绪/板块/焦点/龙虎/荐股），板块页内融合联动与资金流，龙虎页内含每日榜单与席位追踪」；②「营业部席位 + 同花顺 68 个知名游资双视角追踪，关注列表和备注存服务器 SQLite（跨重启同步、盘后自动优先更新）」。 |

## 范围与非目标

- 仅实现已确认的业务流程、数据流和验收场景：买五/卖五席位发布与展示、营业部与知名游资双视角席位追踪、服务端关注席位 CRUD、盘后自动增量采集、7 入口主导航与页面融合。
- **最小实现约束**：不自行增加未被需求支持的业务分支、自动补单重试框架、第三方数据源兜底、本地离线队列、独立后台定时器或荐股模型改写。沿用服务器 LUKS2 加密卷、Go 唯一交易日调度器、现有 Bearer Token 鉴权与 `update.lock` 互斥锁。
- **数据口径诚实约束**：同花顺单席位仅提供净买额 `net_buy_amount`，不伪造单个营业部买入/卖出拆分；「机构专用（`THS59`）」多席位并列时仅展示机构汇总买卖额与家数，单行显示 `—`；复盘历史日期严格截断次日收益与席位操作，禁止未来函数泄露。

## 业务流程图

```mermaid
flowchart LR
    B_TRIG[B_TRIG 收盘/手动查看触发] --> B_CLOSE{B_CLOSE 盘后总榜就绪?}
    B_CLOSE -->|否| B_PEND[B_PEND 保留上次可用日期并标注待发布]
    B_CLOSE -->|是| B_SEAT_FETCH[B_SEAT_FETCH 采集买五卖五与营业部流水]
    B_SEAT_FETCH --> B_PUB[B_PUB 原子发布 dragon 与 seats 视图]
    B_PUB --> B_WS[B_WS 推送 insights_changed 通知客户端]

    B_USER[B_USER 用户切换 7 入口主导航] --> B_VIEW{B_VIEW 目标工作台}
    B_VIEW -->|竞价| B_AUC[B_AUC 集合竞价工作台]
    B_VIEW -->|板块| B_SEC[B_SEC 板块联动 / 资金流页内切换]
    B_VIEW -->|龙虎/榜单| B_DRAG[B_DRAG 每日榜单 + 买五卖五明细]
    B_VIEW -->|龙虎/追踪| B_TRACK[B_TRACK 我的关注 / 活跃营业部 / 知名游资]

    B_DRAG -->|点击席位| B_TRACK
    B_DRAG -->|点击星标 ☆/★| B_FOLLOW[B_FOLLOW 服务端 SQLite 持久化关注与备注]
    B_TRACK -->|点击股票| B_FOCUS[B_FOCUS 跳转焦点 L3 盘口]
```

## 数据流图

```mermaid
flowchart LR
    D_THS[D_THS 同花顺 REST API] -->|stock-institution / dept-history / classic-record / hot_money| D_COLL[D_COLL server_insights.py 采集与校验]
    D_COLL -->|原始响应 JSON| D_DUCK[(D_DUCK 加密 DuckDB market.duckdb)]
    D_DUCK -->|bars + actions + pools + source_files| D_PROJ[D_PROJ 买五卖五关联与席位 T+1 统计投影]
    D_PROJ -->|原子写 {day}.dragon.gz & {day}.seats.gz + version| D_FS[(D_FS /mnt/svc-vault/db/insights)]

    D_SQL[(D_SQL 加密 SQLite state.db hub_followed_seats)] -->|已关注 dept IDs| D_SCHED[D_SCHED Go Scheduler close 任务]
    D_SCHED -->|inbox/{day}-close.job含seats| D_COLL

    D_FS -->|只读日期切片 GET /api/v1/insights/dragon,seats| D_API[D_API Go Hub 受保护 REST]
    D_SQL <-->|GET/PUT/DELETE /api/v1/seats/followed| D_API
    D_API -->|gzip JSON + WS insights_changed| D_UI[D_UI Mac 客户端工作台]
```

## 补充视图

### 持久化实体关系图（ER 图）

新增表 `hub_followed_seats` 与既有自选股表 `hub_watchlist` 并列存放于 Go SQLite 冷库中，用于跨重启保存用户关注的营业部及知名游资备注：

```mermaid
erDiagram
    hub_followed_seats {
        TEXT seat_id PK "营业部 department_id 或 hm:<游资名>"
        TEXT seat_kind "dept 或 hot_money"
        TEXT seat_name "展示名称快照"
        TEXT note "用户自定义备注/别称"
        TEXT created_at "RFC3339 创建时间"
        TEXT updated_at "RFC3339 更新时间"
    }
```

（时序交互完全沿用 `publish-hithink-insights/design.md` 的 Go → `inbox/*.job` → `server_insights.py` → `version` → WebSocket `insights_changed` 链路，不再重复绘制时序图。）

## 节点不变量表

| 图节点／边 | 允许条件 | 禁止行为 | 错误码或状态 |
| --- | --- | --- | --- |
| `B_CLOSE` / `D_PROJ` | `range_days=1` 仅匹配 `rank_type=0`，`range_days=3` 仅匹配 `rank_type=1`；`THS59` 机构专用不拆单行净额 | MUST NOT 跨榜期混配 `net_buy_amount`，MUST NOT 为 `THS59` 或缺失记录伪造估算金额 | 缺失字段输出 `null`（UI 渲染 `—`）；未采席位日标记 `seats_ready: false` |
| `D_PROJ` (`seats` 投影) | `op.day <= day` 且仅当紧邻下一交易日 `next_day <= day` 时计算复权 `next_pct`；胜率与次日均溢价仅统计 `net > 0` 的买方样本 | MUST NOT 在历史日切片中引入 `trade_date > day` 的操作或次日收益（零未来泄露） | 当日及未结算记录 `next_pct: null` |
| `D_API` (`/api/v1/insights/seats`) | 须通过 Bearer Token 鉴权；`date` 合法且 `<= hot.TradeDate()`；复盘严格要求 `file.day == date` | MUST NOT 允许未鉴权读取，MUST NOT 在历史复盘日回退返回实时或晚于选中日的切片 | 未鉴权 `401`；非法或未来日期 `400`；未知 `kind` `404` |
| `D_API` (`/api/v1/seats/followed`) | `PUT` 须满足 `seat_id` 非空且长度 `<= 128`，`seat_kind` 为 `dept` 或 `hot_money`，`seat_name`/`note` 长度 `<= 200` | MUST NOT 接受非法 `seat_kind` 或空 `seat_id`，MUST NOT 允许未鉴权写库 | 未鉴权 `401`；参数非法 `400`；正常保存 `200` |
| `B_USER` / `D_UI` | 全部 7 个工作台原生渲染于 `.stage` 内，不再弹出 `InsightDesk` 覆盖层；`ts.WorkbenchId` 保持原有 6 值契约不变 | MUST NOT 破坏 `contracts.json` 中的 `ts.WorkbenchId`，MUST NOT 在 `components/` 反向导入 `pages/` | 架构门禁退出码 `0` |

## 技术决策（编号裁定）

### D1. 买五/卖五席位对齐与向后兼容扩展
- **裁定**：在 `server_insights.py:dragon` 保持既有 `{day}.dragon.gz` 字段不变的前提下，增量输出 `org_buy`、`org_sell`、`trader_details`、`buy_seats`、`sell_seats`、`seats_ready`。其中 `buy_seats`/`sell_seats` 来自 `dragon-tiger-stock-institution`，按 `(department_id, thscode, day, rank_type)`（`1->0, 3->1`）关联 `dragon-tiger-department-history` 获取 `net`，并在同席位双边出现时标注 `both: true`。
- **标识符**：`server_insights.py:dragon`、`server_insights.py:load_seat_archives`、字段 `buy_seats`/`sell_seats`/`seats_ready`/`trader_details`/`org_buy`/`org_sell`、映射常量 `RANGE_TO_RANK = {1: 0, 3: 1}`、`THS59`。
- **禁止**：MUST NOT 修改或删除已有 `dragon` 视图字段（`net`/`buy`/`sell`/`org`/`money`/`traders`/`buyers`/`sellers`），MUST NOT 为 `THS59` 赋值单行净额。
- **对应**：`B_SEAT_FETCH`、`B_PUB`、`D_PROJ` / 场景 S1、S2。

### D2. 席位追踪日切片投影与防未来函数
- **裁定**：新增 `server_insights.py:seats_view` 发布 `{day}.seats.gz`，统一收敛 `kind="dept"`（营业部，ID 为 `department_id`）与 `kind="hot_money"`（同花顺游资，ID 为 `hm:<name>`）两类追踪主体，包含 `ops`（近 60 条 A 股记录）、复权 `next_pct`、`win_rate`、`avg_next_pct`、`limit_up_rate`、`classic` 与买方同车 `peers`。`initial()` 发布最近 20 个龙虎榜交易日的切片，盘后 `collect()` 采集当日 `dragon-tiger-stock-institution`、活跃席位及任务传入的已关注席位后原子发布。
- **标识符**：`server_insights.py:seats_view`、`server_insights.py:fetch_seat_details`、`server_insights.py:collect`、文件 `{day}.seats.gz`。
- **禁止**：MUST NOT 在 `{day}.seats.gz` 中包含任何 `trade_date > day` 的操作记录或次日行情，MUST NOT 写入超出 `/mnt/svc-vault/db/insights` 的路径。
- **对应**：`D_PROJ`、`D_FS` / 场景 S2、S3。

### D3. 服务端关注席位表与 REST 契约
- **裁定**：沿用既有 `ColdStore` SQLite 模式（`server-go/internal/store/sqlite.go:hub_watchlist`，归属 `tools/architecture/manifest.json` 的 `hub_*` 规则，不变式：仅 `internal/store` 写 `hub_*` 表），新增 `hub_followed_seats` 表及 `FollowedSeat` 模型（`server-go/internal/model/seats.go`）；在 `server-go/internal/api/insights.go` 扩展 `GET /api/v1/insights/seats` 并新增 `GET /api/v1/seats/followed`、`PUT /api/v1/seats/followed/{id}`、`DELETE /api/v1/seats/followed/{id}`；`scheduler/insights.go:syncInsights` 在 `close` 阶段把已关注 `dept` 席位传入 `RequestInsights`。
- **标识符**：`server-go/internal/model/seats.go:FollowedSeat`、`server-go/internal/store/sqlite.go:GetFollowedSeats,UpsertFollowedSeat,DeleteFollowedSeat`、`server-go/internal/api/insights.go:handleInsights,handleFollowedSeatsGet,handleFollowedSeatUpsert,handleFollowedSeatDelete`、表 `hub_followed_seats`、HTTP 状态码 `200`/`400`/`401`/`404`。
- **禁止**：MUST NOT 绕过 `AuthMiddleware`，MUST NOT 在 `GET` 端点触发外部采集或写库副作用。
- **对应**：`D_SQL`、`D_SCHED`、`D_API` / 场景 S3、S4。

### D4. 7 入口主导航重构与零契约破坏
- **裁定**：保留 `client-macos/src/types/api.ts:WorkbenchId` 既有 6 值不变以满足 `tools/architecture/contracts.json` 门禁，新增 `NavWorkbenchId = WorkbenchId | "auction" | "dragon"`；移除 `HubContext.tsx` 中的 `desk`/`openDesk` 全屏覆盖层机制，在 `NavRail.tsx` 与 `App.tsx` 按「总览 `⌘1` / 竞价 `⌘2` / 情绪 `⌘3` / 板块 `⌘4` / 焦点 `⌘5` / 龙虎 `⌘6` / 荐股 `⌘7`」原生渲染；`SectorsPage` 页内提供「板块联动 | 资金流排行」Tab，`DragonPage`（组件位于 `components/InsightDesk.tsx` 供 `App.tsx` 与 `FocusMonitor` 复用以遵守 `components` 不依赖 `pages` 的分层规则）提供「每日榜单 | 席位追踪」Tab；`AlertsRail` 提供「盘中 | 竞价」切换；`CommandPalette` 纳入全部工作台与席位搜索。
- **标识符**：`client-macos/src/types/api.ts:NavWorkbenchId`、`client-macos/src/components/NavRail.tsx:MAIN_ITEMS`、`client-macos/src/context/HubContext.tsx:openSeatTracker,openDragonBoard,toggleFollowSeat,updateSeatNote`、`client-macos/src/components/InsightDesk.tsx:AuctionDesk,DragonWorkbench,SectorsDesk,StockBoard`。
- **禁止**：MUST NOT 修改 `WorkbenchId` 联合类型成员，MUST NOT 在 `components/` 导入 `pages/`，MUST NOT 保留盖住原工作台的 `InsightDesk` 悬浮层。
- **对应**：`B_USER`、`B_VIEW`、`D_UI` / 场景 S5、S6。

## 测试矩阵

| 场景 | 层级 | 断言要点 |
| --- | --- | --- |
| S1 买五/卖五精准对齐与口径保护 | Python 单测 (`pytest`) | `range_days=1` 仅取 `rank_type=0`、`range_days=3` 仅取 `rank_type=1`；同席位双边标 `both=True`；`THS59` 单行 `net=None` 且保留 `org_buy`/`org_sell`；无席位日 `seats_ready=False` |
| S2 席位追踪切片与防未来函数 | Python 单测 (`pytest`) | `seats_view` 合并营业部与游资、`ops` 严格 `<= day`、当日 `next_pct=None`、前日按复权日K算出准确 `next_pct` 与买方 `win_rate`、`peers` 统计正确 |
| S3 盘后采集含席位与已关注优先 | Python 单测 + Go 单测 | `collect("close")` 补采上榜股 `stock-institution` 及活跃+已关注 `dept` 历史并发布 `dragon`+`seats`；Go 调度把已关注 `dept` 传进 `close.job` |
| S4 席位视图与关注列表 REST 接口 | Go 单测 (`go test -race`) | `/api/v1/insights/seats` 鉴权、实盘取最近日、复盘严匹配且不回退；`/api/v1/seats/followed` 增删改查持久化、备注更新、非法 `seat_kind` 返回 `400` |
| S5 7 入口主导航与板块页内融合 | 浏览器 E2E (`verify_replay_isolation.mjs`) | 左侧 7 个主导航可直达；无全屏覆盖层；板块页内切换「板块联动/资金流排行」；异动雷达可切「盘中/竞价」；`⌘K` 搜到竞价、龙虎榜、席位 |
| S6 买五/卖五下钻与席位追踪闭环 | 浏览器 E2E + 真机实连 | 每日榜单与个股龙虎榜展示买五/卖五席位；点击星标持久关注并支持自定义备注；点击席位跳「席位追踪」看每日分组操作；点击股票跳焦点 L3；复盘不串日 |

## 未决问题

无（所有入口结构、追踪维度与存储策略均已由用户确认）。
