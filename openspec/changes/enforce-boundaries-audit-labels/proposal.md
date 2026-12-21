## Why
XUE-22 的第一批工作需要可运行的架构检查和可独立核对的标签候选。旧库把下一有记录日用作 T+1，已有五批样本需按交易日历重审。
## What Changes
并行交付 XUE-23 本地与合并检查入口、XUE-24 只读快照审计和独立候选。保留原有模型、生产读路径、标签和跟踪。未包含 XUE-25 及以后的业务改造。
## Capabilities
### New Capabilities
- architecture-checks，拦截新增越界与契约漂移。
- label-audit，按真实交易日比较并保留独立版本及证据。
### Modified Capabilities
无。审计为独立读路径，旧 features-labels 与 tracking 的正式切换需要另行确认。
## Impact
[上游架构](../define-stockadvisor-architecture/design.md) · [本批设计](design.md) · [核验](verification.md)。检查与审计只在本地或 CI 按需运行。
