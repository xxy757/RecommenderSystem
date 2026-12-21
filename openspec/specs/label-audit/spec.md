# label-audit Specification

## Purpose
TBD - created by archiving change enforce-boundaries-audit-labels. Update Purpose after archive.
## Requirements
### Requirement: 真实下一交易日与隔离候选
审计 SHALL 只读输入，把观察事实、按旧规则推定的日期、候选标签及差异归因分开报告。
#### Scenario: L1 B_T 覆盖不足
- **WHEN** 下一交易日缺失、未到达或池不完整
- **THEN** 保留未知且不跳日，完整空池方可按未命中处理，长假取日历确定的下一日
#### Scenario: L2 D_REV 重跑
- **WHEN** 重新审计同一输入或使用补齐后的新快照
- **THEN** 同一输入结果可重现，新输入生成独立候选，保留旧结果并可核对训练、跟踪和模型证据边界

