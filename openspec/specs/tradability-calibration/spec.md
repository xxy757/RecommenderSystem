# tradability-calibration Specification

## Purpose
TBD - created by archiving change stabilize-hub-and-quant-filters. Update Purpose after archive.
## Requirements
### Requirement: 候选池可成交性硬过滤与评级
系统 SHALL 在向 LLM 提供候选股前执行硬过滤，剔除 T 日全天一字板及封单/流通比超阈值标的，保留换手充分/开板回封标的并标注可成交性评级，同时拦截 LLM 幻觉返回被剔除代码。

#### Scenario: F1 一字板剔除、换手板保留与防幻觉门卫
- **WHEN** 候选池包含全天一字涨停股、超高封单比股与换手充分板（含高换手秒板）
- **THEN** 前两者被硬剔除且不会出现在提示词或最终入库推荐中；换手充分板保留并标注清晰的可成交性评级

### Requirement: 早停段无泄漏概率重校准与原始排序分区分
系统 SHALL 保持 LightGBM 训练的 `scale_pos_weight`，仅在早停段拟合 Platt/Isotonic 概率校准器，在独立留出集输出校准质量指标，并在预测与 API 中清晰区分校准概率与原始排序分。

#### Scenario: F2 校准拟合隔离与向后兼容预测
- **WHEN** 运行三段式滚动训练并在独立留出集评估，随后对目标日执行预测（含仅有旧版 `.pkl` 无校准器文件场景）
- **THEN** 校准器严格仅在 `early_stop` 段拟合，留出集校准斜率改善并输出 `brier_score`/`ece`/`calibration_slope`；预测同时记录校准概率、`raw_score` 与 `calibration_method`，无校准器旧模型兼容回落为 `uncalibrated`

