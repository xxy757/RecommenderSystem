# 变更提案 · 统一调度、独立指标体系与复盘隔离（XUE-15 / XUE-26 / XUE-28）

## 背景与目标

前两批已完成架构防漂移门禁（XUE-23）、交易日历与标签审计/读路径（XUE-24）、版本化快照发布（XUE-25）和三段式时序训练（XUE-17），现基于 `feat/data-foundation` 并行推进第三批核心底座建设：

1. **XUE-15（单调度收口与数据复用）**：持久化全市场股票代码表至 `hub_stock_universe` 实现 Go 重启秒级恢复 L1；Python Worker 通过 `--from-hub` 直接复用 Go 中台已落库数据，避免盘后重复调用 AKShare；默认关闭 FastAPI 内置调度并废弃旧 `scheduler.py`。
2. **XUE-26（独立指标体系与滚动规则统一）**：将综合情绪公式与滚动监控规则从 `store/hot.go`、`store/rolling.go` 抽离到纯计算层 `internal/indicators` 与 `app/indicators`，彻底清除 `store -> provider` 依赖债；新版本 `market.sentiment.v2` 严格区分缺失（`null`）与真实零分（`0.0` · 冰点），与 `v1` 共存可回退；统一 Go 配置与 Python 历史回放滚动参数，支持按日回算情绪并披露可计算天数（不虚构缺失分时）。
3. **XUE-28（复盘与实时查询彻底隔离）**：前后端按 `(mode, trade_date, code, version, req_seq)` 绑定查询上下文，消除历史页面回落实时摘要、先选 A 再选 B 迟到覆盖、实时切历史旧 WS 覆盖、历史切日串数，以及只读查询触发上游刷新/写库副作用。

## 明确不做

- 不改动原始真实业务库 `data/stock_advisor.db`、已训练模型 `models/*.pkl` 或 `.env`。
- 不实现 XUE-27 千股级压力采集优化、XUE-18~21 收益/特征迭代或 XUE-29/30 Agent 运行时。
- 不新增常驻外部服务、消息队列、自动重试或未授权兜底降级。
