## Why
历史行情和同花顺原始数据只在 Mac，服务器只有近期业务数据。
## What Changes
服务器加密卷保存历史基础库，日常同花顺采集直接在服务器入库。保留旧本地文件。
## Capabilities
### New Capabilities
- server-history
### Modified Capabilities
无
## Impact
[设计](design.md)。不改运行中 Go 服务、推荐或回放发布指针。
