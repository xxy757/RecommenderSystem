## Why
同花顺的历史主表和抽样 JSON 尚未覆盖可访问的 A 股短线数据，客户端也没有龙虎榜入口。
## What Changes
按原请求归档授权范围内的 A 股、板块和相关资讯。给出客户端设计与短线对比，保留正式接入决策。
## Capabilities
### New Capabilities
- hithink-archive
### Modified Capabilities
无。
## Impact
使用服务器加密卷历史库 source_files，独立于实时服务，见[设计](design.md)。
