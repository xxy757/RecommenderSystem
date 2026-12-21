# portfolio-backtest-and-ab Specification

## Purpose
TBD - created by archiving change add-portfolio-backtest-and-ab-eval. Update Purpose after archive.
## Requirements
### Requirement: 组合级净值回测与双基准对照
系统 SHALL 仅基于交易所交易日历的精确下一交易日（`track_date == next_session(rec_date)`）按 T+1 开盘等权买入、T+1 收盘卖出口径计算组合日级收益、累计净值、最大回撤、胜率与盈亏比，并同步计算「全买涨停池基准」与「沪深 300 基准」，结果幂等持久化至 `backtest_daily`。

#### Scenario: B1 可买等权净值、一字板空仓与费率切换
- **WHEN** 某策略在连续多个交易日包含普通可买标的、T+1 全天一字涨停不可买标的以及当日全部不可买的场景，并分别按 `0bps` 与 `15bps` 运行回测
- **THEN** 不可买标的被剔除出当日等权收益；当日存在推荐但全不可买时记为空仓日（收益 `0.0%`、净值不变）；`15bps` 仅对实际成交日扣除 `0.15%` 费率；最大回撤、胜率与盈亏比计算准确且结果幂等落表 `backtest_daily`

#### Scenario: B2 零未来函数与缺失基准显式留空
- **WHEN** 输入包含跨日错位跟踪记录（`track_date != next_session(rec_date)`）或某交易日缺少沪深 300 行情
- **THEN** 跨日错位记录不被纳入净值与统计；缺失行情的基准日收益保持 `null` 而非伪造为 `0.0%`，净值平稳延续并准确记录基准覆盖天数

### Requirement: LLM 终审 vs 纯模型 Top-3 对照实验
系统 SHALL 对同一推荐日基于 `model_predictions` 同步追踪「纯模型 Top-3（经同口径可成交性硬过滤）」与「纯模型 Top-3（原始未过滤参考）」的 T+1 可买表现并幂等写入 `model_ab_track_results`，输出 LLM 终审与纯模型 Top-3 在对齐重叠交易日上的累计收益差、日均收益差、胜率差、命中率差与最大回撤差。

#### Scenario: B3 公平对照与原表隔离
- **WHEN** 同一推荐日同时存在 `recommendations` 与 `model_predictions`（含 T 日一字板不可买候选）并执行 A/B 追踪与回测
- **THEN** `model_top3_filtered` 在仅使用 T 日信息的条件下剔除不可买候选后取前 3 名，`model_top3_raw` 保留原始前 3 名；结果独立写入 `model_ab_track_results` 且不改写 `track_results` 原有行与唯一约束；A/B 汇总准确报告重叠日差值

### Requirement: 只读回测查询接口与客户端四曲线对照展示
系统 SHALL 通过 Go 与 Python 只读 API 暴露组合回测曲线、双基准、A/B 对照指标及 T+1 开盘可买跟踪字段，并在 macOS 客户端 `⌘5 AI 选股推荐` 工作台同图展示四条净值曲线、费率切换与 A/B 对比指标。

#### Scenario: B4 Go 只读回测与存量兼容查询
- **WHEN** 客户端请求 `GET /api/v1/backtest/summary` 与 `GET /api/v1/tracking/performance`，无论底层 SQLite 是否已建 `backtest_daily` 表或 `track_results` 是否含新列
- **THEN** 请求均返回合法 HTTP 200 JSON 且零写库、零外网副作用；有数据时返回完整策略指标、A/B 差异与日级净值点

#### Scenario: B5 客户端四曲线与费率切换渲染
- **WHEN** 用户进入 macOS 客户端 `⌘5 AI 选股推荐` 页并在 `0%` 与 `0.15%` 费率模式间切换
- **THEN** 图表与 KPI 摘要栏同步展示 LLM 精选、纯模型 Top-3（可买过滤）、全买涨停池基准与沪深 300 基准四条净值曲线及 LLM 超额贡献差，切换费率无竞态错乱与控制台报错

