# 20 · 选股推荐子模块（Python Worker）ML/金融整改

> 2026-12-09 定位调整：原推荐系统收编为平台内的**「选股推荐子模块」**，以**盘后独立 Python Worker** 形态运行（由 Go 调度器在 15:45 盘后归档后触发，跑完即退出释放 2C2G 内存）。
> 修复顺序仍按依赖：先修统计口径（F-1/F-2/F-5），再修模型校准与对照回测（F-3/F-6/F-7），并逐步接入 L3 涨停全量盘口特征（F-8）。

---

## [~] F-1 评估集泄漏 + 预测加载未来模型（致命）

- 【位置】`app/ml/trainer.py`、`app/ml/predictor.py`
- 【现状核对（2026-12-09）】
  - 已完成一半：`trainer.py` 已实现 `split_by_trade_date`（按交易日边界切分，解决同日横截面渗漏）
  - **仍未完成**：① 当前仍是 80/20 两段切分，`X_val` 同时做早停与评估，指标仍有乐观偏差；② `predictor.py` 始终加载文件名最新模型，补跑历史日期会用到未来模型
- 【整改】
  1. 改为三段式切分：train / early-stop / holdout（如 70/10/20，最后 20% 仅评估不参与早停），AUC 与 P@K 只在 holdout 上报
  2. 预测 `trade_date` 时只允许加载 `model_version <= trade_date` 的最新模型，严禁未来函数
- 【验收】`pytest tests/test_ml.py` 全绿；新增历史回补不加载未来模型的单测

## [~] F-2 is_hit 阈值与 T+1 开盘价收益口径（致命）

- 【位置】`app/services/track_service.py`、`app/config.py`
- 【现状核对（2026-12-09）】
  - 已完成一半：`track_service.py` 已实现 `get_limit_up_threshold` 按板块分派涨停阈值（主板 9.8% / 创业科创 19.6% / 北交 29.4% / ST 4.8%）+ 本地涨停池兜底，且 `tests/test_tracking.py` 已覆盖
  - **仍未完成**：① 收益基准仍是 T 日收盘价 `pre_close`（收盘后才出推荐，实际最早只能在 T+1 开盘买入，收益虚高）；② 阈值表尚未抽到统一配置
- 【整改】新增按 T+1 `open_price` 为买入基准的实盘可实现收益字段（与原涨幅字段清晰区分），统一阈值配置
- 【验收】单测覆盖 T+1 竞价高开/一字板不可买场景；`pytest tests/test_tracking.py` 绿

## [ ] F-3 scale_pos_weight 概率重校准（严重）

- 【位置】`app/ml/trainer.py`、`app/ml/predictor.py`
- 【整改】训练保持类别平衡，预测后使用 Isotonic / Platt 重校准概率（或明确展示层命名为「排序分」而非「涨停概率」）
- 【验收】holdout 校准曲线斜率接近 1；新增校准函数单测

## [x] F-4 评估口径对齐线上 Top-K（严重）

- 【位置】`app/ml/trainer.py`、`app/services/train_service.py`、`app/services/pipeline_service.py`
- 【现状核对（2026-12-09）】已完成：已实现按交易日计算的 `_compute_precision_at_k`，并在 `evaluate_model` 与流水线日志中输出 `precision_at_3`、`precision_at_5`，`tests/test_ml.py` 已覆盖
- 【验收】后续完成 F-1 三段切分后，需在 holdout 集重新核验 P@3/P@5 高于随机基线

## [~] F-5 交易可行性：可成交性过滤（致命，产品层）

- 【位置】`app/services/llm_service.py` + 候选过滤模块
- 【现状核对（2026-12-09）】仅在 Prompt 中加了 `[竞价/秒板]` 标签和风险提示（软约束），尚未做候选池硬过滤
- 【整改】按方案 a 实施候选池硬过滤：剔除 T 日全天一字板及封单/流通比超阈值的标的（大概率 T+1 一字买不进）；保留开板回封/换手充分的标的，并在候选文本标注可成交性评级
- 【验收】过滤函数单测（一字板被剔除、换手板保留）；LLM 不再把买不进的一字板排入主推

## [ ] F-6 组合级回测与基准对照（严重）

- 【位置】新增 `app/services/backtest_service.py`
- 【整改】基于 `track_results` 聚合日级净值曲线（T+1 开盘等权买入）、最大回撤、胜率/盈亏比，与「涨停池等权」「沪深 300」双基准对照，结果落表供 macOS 客户端展示
- 【验收】对历史 `track_results` 跑出完整回测报表，严格无未来函数

## [ ] F-7 LLM 终审 vs 纯模型 Top-N 对照实验（严重）

- 【位置】`app/services/llm_service.py`、`app/repository/track_repo.py`
- 【整改】`track_results` 同步记录「纯模型 Top3」同日表现，在客户端推荐子模块中展示双曲线对照，量化检验 LLM 是否真正带来超额收益
- 【验收】连续跟踪 4 周输出胜率与收益差对比

## [~] F-8 特征补强与 L3 盘口特征反哺（中等 → 高价值）

- 【位置】`app/ml/features.py`、`app/services/feature_service.py`
- 【现状核对（2026-12-09）】
  - 已完成部分：已从 `get_feature_columns()` 移除无源死列并保留 NaN；`feature_service.py` 已计算当日板块涨停家数写入 `sector_strength`（但尚未加入 `get_feature_columns()`）
  - 仍缺失：`volume_ratio` 仍为 `None`
- 【整改】
  1. 近期：接入 Go 数据中台的准确日频/板块数据，将 `sector_strength`（及概念板块热度）和 `volume_ratio` 纳入模型特征
  2. 进阶（依赖 `HUB-5` 涨停焦点全量数据）：提炼高含金量盘口特征（封单稳定度、封板前大单净额、开板回封大单强度、封单撤单率）
- 【验收】特征表无恒空列；新特征在 holdout 上带来正增益

## [ ] F-9 幸存者偏差与已知限制文档化（中等）

- 【位置】`docs/architecture.md` 已知限制章节
- 【整改】明确记录样本池偏差（仅涨停池快照）、`label=0` 不区分小赚与大面、东财“主力资金”为估算口径而非官方明细等限制
- 【验收】文档更新完成
