# 20 · 选股推荐子模块（Python Worker）ML/金融整改

> 2026-12-09 定位调整：原推荐系统收编为平台内的**「选股推荐子模块」**，以**盘后独立 Python Worker** 形态运行（由 Go 调度器在 15:45 盘后归档后触发，跑完即退出释放 2C2G 内存）。
> 修复顺序仍按依赖：先修统计口径（F-1/F-2/F-5），再修模型校准与对照回测（F-3/F-6/F-7），并逐步接入 L3 涨停全量盘口特征（F-8）。

---

## [x] F-1 评估集泄漏 + 预测加载未来模型（致命）

- 【位置】`app/ml/trainer.py`、`app/ml/predictor.py`
- 2026-12-21 在隔离验收区完成。按交易日三段切分，剔除标签跨段行，留出仅用于最终评估。正式预测先按交易日选择合法模型，记录实际使用版本。
- [时序样本与验收](../../openspec/changes/archive/2026-12-21-publish-snapshots-and-align-training/verification.md)。未上线、未追溯覆盖旧预测。

## [x] F-2 is_hit 阈值与 T+1 开盘价收益口径（致命）

- 【位置】`app/services/track_service.py`、`app/config.py`、`server-go/internal/store/sqlite.go`
- 2026-12-21（`v0.3.0` / `XUE-18`）已完成：板块涨停阈值抽离至 `app/config.py:LIMIT_UP_THRESHOLDS`；新增 `open_max_return`/`open_close_return`/`is_buyable`/`buyability_reason` 与幂等列迁移；`v0.4.0` 补齐 Go 只读透出与 SQLAlchemy `DATE` 列兼容。

## [x] F-3 scale_pos_weight 概率重校准（严重）

- 【位置】`app/ml/calibrator.py`、`app/ml/trainer.py`、`app/ml/predictor.py`
- 2026-12-21（`v0.3.0` / `XUE-19`）已完成：训练保留类别平衡，Platt/Isotonic 校准严格仅在 `early_stop` 段拟合（零 holdout 泄漏），输出校准概率 `limit_up_prob` 与 `raw_score`。

## [x] F-4 评估口径对齐线上 Top-K（严重）

- 【位置】`app/ml/trainer.py`、`app/services/train_service.py`、`app/services/pipeline_service.py`
- 【现状核对（2026-12-09）】已完成：已实现按交易日计算的 `_compute_precision_at_k`，并在 `evaluate_model` 与流水线日志中输出 `precision_at_3`、`precision_at_5`，`tests/test_ml.py` 已覆盖
- 【验收】后续完成 F-1 三段切分后，需在 holdout 集重新核验 P@3/P@5 高于随机基线

## [x] F-5 交易可行性：可成交性过滤（致命，产品层）

- 【位置】`app/services/tradability_filter.py`、`app/services/llm_service.py`
- 2026-12-21（`v0.3.0` / `XUE-19`）已完成：候选池硬过滤剔除 T 日全天一字板及高封单/流通比标的，并在 `LLMService.recommend` 中增加防幻觉拒绝门卫。

## [x] F-6 组合级回测与基准对照（严重）

- 【位置】`app/services/backtest_service.py`、`app/repository/backtest_repo.py`、`server-go/internal/store/backtest.go`、`client-macos/src/pages/Recommender/index.tsx`
- 2026-12-21（`v0.4.0` / `XUE-20`）已完成：按精确下一交易日与 T+1 开盘可买口径计算净值、最大回撤、胜率/盈亏比，落表 `backtest_daily`（支持 `0bps`/`15bps`），对照「全买涨停池」「沪深 300」双基准并接入 macOS 客户端四曲线展示。见[验收报告](../../openspec/changes/archive/2026-12-21-add-portfolio-backtest-and-ab-eval/verification.md)。

## [x] F-7 LLM 终审 vs 纯模型 Top-N 对照实验（严重）

- 【位置】`app/services/backtest_service.py`、`app/services/track_service.py`、`app/repository/backtest_repo.py`、`client-macos/src/pages/Recommender/index.tsx`
- 2026-12-21（`v0.4.0` / `XUE-20`）已完成：独立落表 `model_ab_track_results` 同步追踪「纯模型 Top-3（可买过滤）」与「纯模型 Top-3（原始参考）」，在严格对齐重叠交易日输出收益/胜率/命中率/回撤差并接入客户端同图对照（历史 18 日回放已验证有效，持续实盘跟踪待运行积累）。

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
