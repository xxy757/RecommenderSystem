## ADDED Requirements
### Requirement: 服务器集中保存
所有基础数据 SHALL 保存在服务器数据库。
#### Scenario: S1 历史导入 D1
- **WHEN** 迁移本地历史
- **THEN** 服务器可查询历史行情、三池、复权、板块、清单和快照，保留旧副本
#### Scenario: S2 增量 B1
- **WHEN** 收盘补采交易日
- **THEN** 完整结果入库，重复执行不重复记数，缺页不得提交当日
#### Scenario: S3 同花顺 D4
- **WHEN** 同花顺返回原始数据
- **THEN** 服务器保留原文和交易日，不改变东财快照
