# snapshot-publication Specification

## Purpose
TBD - created by archiving change publish-snapshots-and-align-training. Update Purpose after archive.
## Requirements
### Requirement: 数据集快照
系统 SHALL 记录来源、交易日、可见时间、覆盖、缺失字段及修订标识。
#### Scenario: P1 B_Q 清空和缺失
- **WHEN** 池先非空，随后成功返回空数组，再请求失败
- **THEN** 当前池先清空，随后显式标过期或失败，保持原观测时刻，缺失资金流不表示真实零
#### Scenario: P2 D_SQL 发布一致性
- **WHEN** 重新导入同批次、不同日期或中途失败
- **THEN** 同批次复用，跨日不命中旧缓存，发布前失败不破坏上一版，保留证据并可显式回退

