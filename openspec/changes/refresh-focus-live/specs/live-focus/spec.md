## Purpose
缩短行情等待时间，保持回放隔离。
## ADDED Requirements
### Requirement: 焦点实时更新
盘中 SHALL 按[设计](../../design.md)独立采集快照和分笔。
#### Scenario: S1 盘口
- **WHEN** 全市场和焦点并行刷新
- **THEN** 目标周期分别为 6 秒和 2 秒，跳过回退行情
#### Scenario: S2 优先轮询
- **WHEN** 沪深池内有订阅或异动
- **THEN** 每秒优先选中股、轮换异动且保留普通股名额，北交所慢源独立运行
#### Scenario: S3 实时与复盘
- **WHEN** 客户端切换股票或日期
- **THEN** 实时列表、盘口、分笔与分时更新，旧股或实时消息不覆盖复盘
