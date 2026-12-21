# capacity-verification Specification

## Purpose
TBD - created by archiving change stabilize-hub-and-quant-filters. Update Purpose after archive.
## Requirements
### Requirement: 三档规模可复现离线容量压测
系统 SHALL 提供离线压测命令 `server-go/cmd/capbench`，基于真实 `HotStore`、`ColdStore` 与 `Collector` 执行 1,000 / 1,700 / 4,600 只监控池压测并输出可量化资源报告。

#### Scenario: C1 三档容量压测输出完整资源指标
- **WHEN** 运行 `capbench` 覆盖 1,000、1,700、4,600 三个档位
- **THEN** 输出每档的轮询时延（p50/p95/max）、内存占用、CPU 耗时、SQLite 与五档文件磁盘占用、盘后归档耗时、每股缺口及容量建议

### Requirement: 严格区分轮询成功、五档采样覆盖与分笔完整状态
系统 SHALL 在内存覆盖率遥测与只读接口 `GET /api/v1/system/coverage` 中区分轮询成功、按在池有效时段为分母的五档覆盖率（目标 99% 标明待确认）及无独立真值时的分笔状态。

#### Scenario: C2 覆盖率口径与无真值显式标注
- **WHEN** 焦点池成员经历多轮 L1/L3 采集（含部分缺失）后查询 `GET /api/v1/system/coverage`
- **THEN** 返回准确轮询成功率、五档在池分母覆盖率与每股缺口，分笔完整状态显式标注为 `unverified_no_ground_truth`，且该只读查询不触发上游抓取或数据库写入

