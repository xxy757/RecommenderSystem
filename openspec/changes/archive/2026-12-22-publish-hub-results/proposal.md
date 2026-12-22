## Why
云端行情服务缺少近期日线及本机选股结果，桌面端无法查看累涨条件和推荐。早盘发生多次退出，原有构建没有保留崩溃堆栈。
## What Changes
补近期焦点输入，标注累涨，同步四表，复核并修复并发崩溃。
## Capabilities
### New Capabilities
- hub-result-sync
### Modified Capabilities
无。复用既有滚动规则、鉴权和回测。
## Impact
[设计](design.md)涉及 Mac、加密卷 SQLite、Go 和桌面端。
