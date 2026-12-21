# market-history Specification

## Purpose
TBD - created by archiving change build-market-history. Update Purpose after archive.
## Requirements
### Requirement: 数据覆盖
系统 SHALL 按品种记录可用日期和真实失败，保留可复算的本地行情。
#### Scenario: H1 B_OK 数据不完整
- **WHEN** 参数超出可查范围、限额或分页缺失
- **THEN** 记录失败，保留已成功数据，不把缺失报告为零，日限额停止采集

### Requirement: 复权回放
系统 SHALL 按当日可用信息回放涨幅与触板信号，分析输出与在线监控共用计算口径。
#### Scenario: H2 B_RET 当日除权
- **WHEN** 已有连续交易日且除权事件生效
- **THEN** 以除权参考价计算当日涨幅，不提前使用未来事件，保留原始价格
#### Scenario: H3 B_REPLAY 逐日还原
- **WHEN** 当日触板含炸板或五日涨幅至少20%或十日涨幅至少30%
- **THEN** 跟踪到最新触发后的第十个交易日，输出新增、续期、退出和池内规模并区分历史覆盖范围

