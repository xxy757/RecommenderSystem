## MODIFIED Requirements
### Requirement: 步骤隔离执行
系统 SHALL 按输入依赖隔离建库、拉数、特征、标签、训练、预测、推荐和跟踪，逐步报告结果。见[设计](../../design.md) D_W。
#### Scenario: 某步失败
- **WHEN** 关键输入不完整或步骤失败
- **THEN** 依赖步骤阻止，无关步骤可继续，汇总明确 partial 或 error
#### Scenario: 全部成功
- **WHEN** 所有必要步骤成功
- **THEN** 整体状态为 success，每步附带结果说明
#### Scenario: P3 调度
- **WHEN** 分笔缺失、导出失败、进程正常退出但业务部分失败或同一快照重启重跑
- **THEN** 非关键分笔不阻塞日线，缺失产物不得报成功，已完成批次不重复执行
