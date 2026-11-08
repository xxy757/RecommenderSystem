# 20 · ML/金融缺陷整改（打包前必须修完，否则打完包又得重打）

> 全部动 `app/` Python 代码。修复顺序按依赖：F-1/F-2/F-5 是统计口径问题（影响所有下游数字），
> 先修口径再修模型，最后加回测层。

---

## F-1 评估集泄漏（致命：当前所有指标虚高）

- 【位置】`app/ml/trainer.py:206-232`（run_rolling_train）+ `evaluate_model`
- 【问题】X_val 既做早停又做评估——早停在验证集上择优后，同一集合再报 AUC/precision 是乐观偏差；且时序切分无 embargo，同日股票横截面相关渗漏
- 【整改】三段式切分：train / early-stop / holdout（如 70/10/20，最后 20% 只评估不碰）；AUC 只在 holdout 上报
- 【验收】`run_tests tests/test_ml.py`；新指标低于旧指标属预期（挤掉了水分），如 AUC 降幅 >0.1 需人工复核特征
- 【备注】修完后 models/ 下的历史模型全部作废，需重训

## F-2 is_hit 9.8% 硬编码（致命：命中率统计失真）

- 【位置】`app/services/track_service.py:118`
- 【主板】阈值 10%（含税差）；【创业板/科创板】20%；【ST】5%；【北交所】30%
- 【整改】按 stock_code 前缀分派阈值（60/68 → 20%，ST 需查名称前缀，其余 10%）；阈值表放 config.py
- 【验收】新增单测：构造 300xxx 涨 15%（命中）、600xxx 涨 15%（未命中，主板涨停为 10%）、ST 股涨 4.9%（未命中）三例；`run_tests tests/test_tracking.py` 绿
- 【备注】is_hit 定义是「T+1 收盘涨停」，track 表已有 close_return 可直接重算历史

## F-3 scale_pos_weight 与线上口径错位（严重）

- 【位置】`app/ml/trainer.py:151-155,189`、`app/ml/predictor.py`
- 【整改】训练保持 scale_pos_weight，预测后用 isotonic/PuR 重校准概率；或改为 LightGBM 原生 `is_unbalance`；展示层把「模型评分」改为校准后概率并注明「非真实涨停概率」→ 过单时裁定
- 【验收】reliability curve（校准曲线）斜率≈1；新增校准函数单测
- 【备注】Top-20 排序不受校准影响（单调变换），LLM prompt 里的评分语义会变

## F-4 评估口径对齐线上使用口径（严重）

- 【验证指标】加 precision@k（k=3/5，对应 LLM 实际从 Top-20 选 3-5 只）与 hit-rate@k，替代裸 precision
- 【位置】`app/ml/trainer.py evaluate_model`、`app/services/llm_service.py:209-218`
- 【整改】evaluate_model 增加 precision@3/@5；训练日志同步输出
- 【验收】新指标在 holdout 上非平凡（>随机基线）即通过
- 【备注】LLM 最终名单与纯模型名单需分开统计（见 F-7）

## F-5 交易可行性：可成交性过滤（致命，产品层）

- 【位置】`app/services/llm_service.py`（候选构建）+ 新增过滤模块
- 【问题】预测目标「T+1 继续涨停」≈ 一字板 ≈ 买不进；能买进的恰是炸板的。当前推荐逻辑无任何可成交性意识
- 【整改】两选一（过单时裁定）：
  - a) 候选池过滤：剔除 T 日已一字板 + 剔除封单/流通比 > 阈值的（T+1 大概率一字开盘）
  - b) 改预测目标为「T+1 开盘可买入时的收益分布」——工程量大，需要重拉历史分时数据，建议 v2 再做
- 【验收】方案 a：过滤函数单测（一字板被剔除、烂板保留）；LLM 候选文本标注「T+1 预计开盘溢价」
- 【备注】这是「系统金融上是否成立」的核心，也是小圈子使用时最容易被骂的点——推荐了买不进的票

## F-6 组合级回测与基准对照（严重）

- 【位置】新增 `app/services/backtest_service.py`（或独立脚本）
- 【整改】基于 track_results 聚合：日级净值曲线（等权买入推荐名单）、最大回撤、胜率/赔率、与「全买涨停池」「沪深300」双基准对照；数据落表 backtest_daily
- 【验收】对历史已有 track_results 跑出完整报表；净值曲线无未来函数（T+1 开盘买入口径）
- 【备注】不改模型，纯读侧——这是你判断系统是否值得推广的唯一可靠依据

## F-7 LLM 终审 vs 纯模型对照实验（严重）

- 【位置】`app/services/llm_service.py`、`app/repository/track_repo.py`
- 【整改】track_results 增列记录「纯模型 Top3」同日表现；前端展示两列对照
- 【验收】跑 4 周后能回答「LLM 有没有加值」（命中数/收益差 t 检验样本量即可，不追求显著性）
- 【备注】当前 LLM 只在 ModelPrediction 表里挑 Top-20 给 DeepSeek，其贡献从未被度量

## F-8 特征补强：volume_ratio / sector_strength（中等）

- 【位置】`app/services/feature_service.py:100-101`（恒 None）
- 【整改】volume_ratio 用量比数据补齐；sector_strength 暂无数据源则从特征列与文档中移除，不留死列
- 【验收】特征列无恒空列（coerce_numeric_frame 单测已覆盖 dtype 问题）；新增特征有数据
- 【备注】恒 None 列经 coerce_numeric_frame 填 0，模型静默学到噪声

## F-9 幸存者偏差记录（中等）

- 【位置】docs/architecture.md 已知限制章节（新增）
- 【文档化】股票池=每日涨停快照，退市/停牌股消失；label=0 不区分小赚与大面。明确写入系统已知限制，推广时不作承诺
- 【验收】文档更新；免责声明文案待 REL-6 复用
