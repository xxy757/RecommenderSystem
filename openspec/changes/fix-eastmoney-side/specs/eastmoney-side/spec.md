## ADDED Requirements

### Requirement: 东方财富分笔方向
系统 SHALL 将东方财富分笔方向 1 识别为卖出，2 识别为买入，其他识别为中性。

#### Scenario: 买卖和中性
- **WHEN** 分笔方向依次为 1、2、4 和未知码
- **THEN** 输出依次为 S、B、N、N，金额和大单判定不变
