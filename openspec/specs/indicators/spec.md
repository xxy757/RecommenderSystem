# indicators Specification

## Purpose
TBD - created by archiving change unify-hub-indicators-replay. Update Purpose after archive.
## Requirements
### Requirement: 独立版本化情绪指标
系统 SHALL 在独立纯计算层（Go `internal/indicators`、Python `app/indicators`）实现版本化情绪公式与阶段划分，`store` 层不得包含公式计算或依赖 `provider`。
#### Scenario: I1 I_CHK 缺失、真实零与边界划分
- **WHEN** 输入全部缺失、部分缺失、真实零分、ST 口径差异及 0/30/50/70 边界样例
- **THEN** `market.sentiment.v2` 在缺必需分项或分母为零时返回 `sentiment_score = null`、`stage = unavailable` 并保留可用分项及 `missing_reasons`；真实零分返回 `0.0` 与 `freezing/冰点`；`market.sentiment.v1` 保留对照语义且 Go 与 Python 结果逐项一致

### Requirement: 指标版本共存与回退
系统 SHALL 按 `(trade_date[, time_label], formula_version, st_scope)` 持久化分钟与日频情绪指标并绑定 `snapshot_id`，支持按版本读取与回退。
#### Scenario: I2 D_IND 双版本共存与切换
- **WHEN** 同一交易日同时写入 `v1` 与 `v2` 指标并通过默认配置或查询参数切换版本
- **THEN** 不同版本互不覆盖，回退后返回对应版本的精确分数、阶段与分项

### Requirement: 滚动监控规则跨端统一
系统 SHALL 让 Go 在线滚动规则与 Python 历史回放共用可配置 `FocusRules`，并在默认与非默认参数下保持结果一致。
#### Scenario: I3 IND_GO/IND_PY 默认与非默认参数对账
- **WHEN** 分别以默认参数（5日20%、10日30%、续期10日）与非默认参数（如 5日25%、10日35%、续期7日）运行 Go 与 Python 滚动判定
- **THEN** 两端输出的在池股票、最近触发日、触发原因与到期日完全一致

### Requirement: 历史按日情绪回算披露
系统 SHALL 支持按日回算具备充分输入的历史情绪指标，并明确披露可计算天数，不得虚构缺失的历史分时。
#### Scenario: I4 HIST_OUT 历史回算与分时边界
- **WHEN** 对历史行情与池数据执行按日情绪回算
- **THEN** 仅对输入齐备的日期产出完整得分，报告可计算天数与缺口分布，且明确标记缺失分时不可还原

