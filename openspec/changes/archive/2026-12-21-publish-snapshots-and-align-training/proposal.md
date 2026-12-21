## Why
第一批核验确认了 63 条因交易日期偏移导致的标签变化、20 条错日跟踪、115 条预测版本超前，以及上游缺数和业务状态无法准确传播。第二批把这些约束落实在独立源码快照。
## What Changes
- XUE-25 定义逐数据集的快照质量、修订与发布，盘后只消费可用依赖。区分实时与历史产物，保留回退证据。
- XUE-24 以交易日历约束标签与跟踪，候选复核后才允许显式切换。
- XUE-17 分开训练、早停、留出，历史预测只能读取当日或更早的模型。
## Capabilities
### New Capabilities
- snapshot-publication：发布、错误和重复运行。
### Modified Capabilities
- features-labels、tracking、model-training、pipeline：下一交易日、时序评估、步骤就绪和状态传播。
## Impact
[设计](design.md) · [第一批](../enforce-boundaries-audit-labels/verification.md) · [大纲](../define-stockadvisor-architecture/design.md)。只在隔离工作区开发，业务库、模型不原地迁移。XUE-15 单调度和全面复用、XUE-18 收益改口径、部署不在此批。
