## Why
StockAdvisor 已有 Go 中台、Python 推荐、历史回放和 macOS 客户端。存储、指标、研究与应用的依赖交叉，新增 Agent 或替换供应商可能改变已有统计口径。需要一套可以审查、可演进的边界。
## What Changes
交付当前工作区的只读架构审查、五层目标架构、数据契约、可执行检查设计、分批迁移与 Linear 项目大纲。用户要求先不改代码，本轮不实现检查、不改库、不迁移、不部署。
## Capabilities
### New Capabilities
- architecture-governance：约束事实、指标、策略、Agent 和展示的归属、验证与变更同步。
### Modified Capabilities
无。后续实现分别修订 data-ingest、features-labels、model-training、pipeline、recommendation、tracking 等受影响规格。
## Impact
[设计](design.md) · [代码审查](review.md) · [规格](specs/architecture-governance/spec.md) · [阶段计划](tasks.md) · [核验记录](verification.md)
