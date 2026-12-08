# recommendation Specification

## Purpose

把模型评分最高的候选股与当日市场概况交给 DeepSeek，由 LLM 选出 3~5 只次日关注标的并给出理由与风险提示，写入 `recommendations`。系统只做推荐，不下单。

> 本文件为 2026-11-19 依据现有代码补写的**现状基线**，不代表目标设计；已知缺陷见文末，修复须走 change。

## Requirements

### Requirement: LLM 可用性开关

系统 SHALL 在未配置 DeepSeek key（为空或为示例占位值）时跳过 LLM 推荐，且不影响流水线其他步骤。

#### Scenario: 未配置 key

- **WHEN** 未配置有效 key 时运行推荐步骤
- **THEN** 不调用外部接口，不写入推荐，返回空列表

### Requirement: 候选构建与提示词

系统 SHALL 取当日模型评分前 20 名作为候选，连同当日市场情绪（当日缺失时用最近交易日）组成中文提示词，要求 LLM 以 JSON 数组返回 `stock_code`、`stock_name`、`rank`、`reason`、`risk`。

#### Scenario: 当日无预测

- **WHEN** 当日没有模型预测
- **THEN** 提示词中候选区注明“暂无模型预测数据”

### Requirement: 推荐入库

系统 SHALL 解析 LLM 返回的 JSON，为每条推荐附上该股当日模型评分，并以 `(trade_date, stock_code)` 幂等写入 `recommendations`。

#### Scenario: 响应无法解析

- **WHEN** LLM 返回内容中没有可解析的推荐
- **THEN** 不写入推荐，记录告警

## Known Issues（基线缺陷，待 change 修复）

- 候选池没有可成交性过滤，可能推荐一字板等买不进的股票（F-5）。
- 同日重跑时，旧名单中不在新名单的股票不会被删除，名单会累积。
- LLM 相对纯模型是否加分从未被度量（F-7）。
