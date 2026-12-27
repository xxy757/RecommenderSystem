## Why
同花顺历史库已有数据，但桌面端不能浏览，且增量仍需手动执行。
## What Changes
在既有调度上按交易日自动采集竞价、龙虎榜和板块关系，发布到桌面端。
## Capabilities
### New Capabilities
- hithink-desk
### Modified Capabilities
无。
## Impact
新增只读接口、通知和服务器按需运行的历史采集进程。[设计](design.md)
