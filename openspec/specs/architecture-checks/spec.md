# architecture-checks Specification

## Purpose
TBD - created by archiving change enforce-boundaries-audit-labels. Update Purpose after archive.
## Requirements
### Requirement: 增量架构约束
系统 SHALL 提供本地和合并检查入口，定位违规路径、规则及对应任务。
#### Scenario: A1 B_G 越层
- **WHEN** 新代码直接或间接引入越层依赖，或不能完成必要检查
- **THEN** 报告原因并非零退出，已登记的具体旧例外不能豁免新边
#### Scenario: A2 D_GATE 数据和契约
- **WHEN** 出现未经授权的写入或受保护契约发生不兼容变化
- **THEN** 检查拒绝，合法样本通过，运行时写入测试仅使用临时数据

