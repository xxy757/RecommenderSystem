# data-ingest Specification

## Purpose

收盘后从 AKShare（东方财富接口）拉取当日涨停池与市场广度，写入 `daily_limit_up` 和 `daily_sentiment`，作为特征、标签与 LLM 市场概况的唯一数据来源。

> 本文件为 2026-11-19 依据现有代码补写的**现状基线**，不代表目标设计；已知缺陷见文末，修复须走 change。

## Requirements

### Requirement: 涨停池入库

系统 SHALL 按交易日拉取当日涨停池，并以 `(trade_date, stock_code)` 为唯一键幂等写入 `daily_limit_up`；股票代码 MUST 保存为 6 位字符串。

#### Scenario: 正常交易日入库

- **WHEN** 对某交易日运行数据步骤且接口返回 N 只涨停股
- **THEN** `daily_limit_up` 中该日存在 N 条记录，重复运行不产生重复行

#### Scenario: 当日无数据

- **WHEN** 接口返回空结果（非交易日或尚未收盘）
- **THEN** 不写入涨停记录，步骤返回涨停数 0 并记录告警

### Requirement: 市场情绪入库

系统 SHALL 每个交易日在 `daily_sentiment` 写入一行情绪数据：上涨/下跌/跌停家数、涨停家数、炸板数、最高连板高度，以及炸板率 = 炸板数 /（炸板数 + 涨停数）。

#### Scenario: 市场广度拉取失败

- **WHEN** 市场广度接口异常
- **THEN** 涨跌家数字段为空，情绪行仍写入，步骤结果的失败任务列表包含 `market_breadth`

### Requirement: 网络请求重试

系统 SHALL 对每次 AKShare 调用按配置的次数与间隔重试，最终失败时返回空结果而非抛出异常。

#### Scenario: 接口持续失败

- **WHEN** 某接口在全部重试后仍失败
- **THEN** 调用方收到空数据并记录错误日志

## Known Issues（基线缺陷，待 change 修复）

- 市场广度取自**实时快照**（全市场现价），对历史日期回补时得到的是运行当天的数据，历史情绪失真。
- “昨日涨停今日表现”数据被拉取但未入库，属无效请求。
