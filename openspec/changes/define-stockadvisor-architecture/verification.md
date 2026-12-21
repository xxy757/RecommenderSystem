# 核验记录 · D1

**本轮只有设计、只读核查和项目同步。** 以下数据来自 2026-12-21 本机工作区。HEAD 为 b6abf90851ad，审查包括当时未提交的 Go、Python、Tauri 和 OpenSpec；单独检出该提交不等价。主库使用只读连接，历史 DuckDB 使用 read_only。未写业务数据、未执行流水线、未启动行情采集、未变更生产或提交。

|需求|图节点|审查锚点|本轮证据与限制|
|---|---|---|---|
|G1|A_MET、A_PORT|store/hot.go、rolling.go|静态确认规则与存储耦合。未实施依赖检查|
|G2|D_RAW、D_REL|collector.go、history_source.py、history_build.py|核对本地数据集，跨库故障与空集路径待实测|
|G3|D_IND|computeSentimentScore、daily_sentiment、format.ts|零输入公式推演为 60，旧表 40 行中综合分非空 0 行。未运行真实页面或回算情绪|
|G4|B_DAY、B_EVAL|trade_date.py、label_service.py、trainer.py|逐股核对结果见 [R01](review.md)，未改标签、未重训或评估收益|
|G5|R、X、P|历史库 members、returns、[筛选示例](../archive/2026-12-21-build-market-history/screen.sql)|按同等条件只读核对 815、34、11、2。尚未实现 Agent、交割单学习或沙箱|
|G6|B_PUB、XUE-22|scheduler.go、python_worker.go、run_pipeline.py|静态审查状态传播，未模拟进程错误。Linear 已回读|

## 可重复的只读核对

1. 从 data/stock_advisor.db 选择 stock_features 中标签非空的日期、代码和标签。总数 3,054。按当前函数语义，在十个自然日内先找 daily_limit_up 的最早可用日，再查 daily_sentiment。
2. 从 data/history/market.duckdb 的 sessions 取严格下一交易日。差异落在五个样本日，涉及 335 条。对这些股票逐一判断其在两日同花顺 pools 中是否属于 limit-up，两个日期的结果相差 63 条。较晚日与旧标签在这些样本内差异为零。该比较没有证明历史运行时实际选择的文件，也没有把所有来源说成相同。
3. 对 replay 仅统计 pool_window 为真者，241 日、平均 1,004、峰值 1,684，关联 members 有 241,964 股日。按 12 月 18 日成员与 returns 关联，保留缺数者，五日涨幅达标 34，其中最近原因为触板 11。历史证据范围见[历史验收](../archive/2026-12-21-build-market-history/verification.md)。
4. 主库有 hub_daily_bars 117,108 条。旧 Go 独立库日情绪 0、分钟情绪 1。主库当前尚无 Go 的两张情绪表。本轮未运行服务自动建表。

## 项目同步

Xue 工作区 XUE 团队，项目 [StockAdvisor 股票监控与数据中台](https://linear.app/xxxue/project/stockadvisor-股票监控与数据中台-b62e58549d47)。采用 [XUE-22](https://linear.app/xxxue/issue/XUE-22) 作为长期大纲父任务，回读 XUE-23 至 XUE-30 全部直属且为 Backlog。存量 16 张票标题、描述和状态保持不变。同步后项目列表 25 张，未截断。项目简介没有被覆盖。无自动同步服务，后续按 G6b 在变更交付时更新。

## 验证范围

只检查架构文档、链接、Mermaid 渲染、OpenSpec 结构、Linear 内容及只读数据。未运行应用单测、页面交互、性能和部署测试。旧测试结果仅由前期变更各自负责。

OpenSpec 严格校验、Git 空白检查通过。七张 Mermaid 图由 Chrome 驱动的 Mermaid CLI 渲染，静态阅读版嵌入七张 SVG，检查了 XML、目录锚点和本地引用。未做整页视觉验收。Markdown 是可编辑来源。
