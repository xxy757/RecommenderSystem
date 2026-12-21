## Why
现有导入只保留约 21 个交易日，不能评估长期监控池规模。用户确认先执行同花顺能力验证与历史建库。
## What Changes
核对源数据、持久化历史、按当时可用的收盘和除权数据回放重点池。提供独立分析输入。此次不部署、不改推荐模型，不启用 Agent。
## Capabilities
### New Capabilities
- market-history，历史库、覆盖审计及按日回放。
### Modified Capabilities
无。在线焦点池保留原有策略参数与服务接口，统一涨幅的复权口径。
## Impact
[设计](design.md)覆盖 DuckDB、Parquet、SQLite 与在线涨幅计算。Agent 只记录后续产品边界。
