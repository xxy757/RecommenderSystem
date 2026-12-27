## Why
当日焦点池会截断到 150 只，无法跟踪强势股跨日走势。
## What Changes
用最近一次达标日驱动滚动跟踪，补齐前十个交易日基础数据，留存池内明细。保留自选和原有推荐逻辑。
## Capabilities
### New Capabilities
- rolling-focus：跨日监控与分析归档。
### Modified Capabilities
无。
## Impact
Go 调度、采集、焦点 API、SQLite 与盘后分析文件。见 [设计](design.md)。

焦点票统一排除 ST，保留自选记录和原始市场池。
