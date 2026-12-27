## 1. 实现

- [x] 1.1 在 `server_insights.py` 实现买五/卖五席位关联、知名游资单股净额透出、`seats_view` 席位追踪投影（含复权次日涨跌幅、胜率、经典战绩与同车席位）及盘后自动采集更新（对应 S1、S2、S3 / `D_COLL`、`D_PROJ`）。
- [x] 1.2 在 `server-go` 新增 `hub_followed_seats` 持久化表、`FollowedSeat` 模型、`/api/v1/insights/seats` 读接口、`/api/v1/seats/followed` 增删改查接口（含 CORS `PUT` 放行），并在收盘调度任务透传已关注席位（对应 S2、S3、S4 / `D_SQL`、`D_SCHED`、`D_API`）。
- [x] 1.3 重构 Mac 客户端 7 入口主导航（移除 `InsightDesk` 覆盖层，合并 `板块` 页内双 Tab，清理 `情绪`/`焦点` 旧按钮，升级 `AlertsRail` 与 `⌘K`），保持 `WorkbenchId` 公共契约不变（对应 S5 / `B_USER`、`B_VIEW`）。
- [x] 1.4 在 Mac 客户端实现买五/卖五营业部席位明细组件（复用在「龙虎 → 每日榜单」与「焦点 → 龙虎榜」）以及「龙虎 → 席位追踪」工作台（我的关注、自定义备注、活跃营业部、知名游资、按日分组操作流水、同车席位与双向联动）（对应 S1、S4、S6 / `B_DRAG`、`B_TRACK`）。

## 2. 验证

- [x] 2.1 补充并运行 Python 单测、Go 全量及竞态测试、架构门禁 `tools/architecture/check.py`、TypeScript 编译与浏览器 E2E 回归验证（覆盖 S1–S6）。
- [x] 2.2 部署服务端镜像与 `server_insights.py` 到 `voice-screen`，重算发布包含买五/卖五与席位追踪的加密视图，实连生产隧道进行真数据浏览器逐页检查，重新打包签名并启动 Mac 客户端，并在 `verification.md` 记录证据。
