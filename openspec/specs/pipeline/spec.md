# pipeline Specification

## Purpose

把数据、特征、标签、训练、预测、LLM 推荐、跟踪串成一次可重复运行的日终流水线，并提供 CLI、定时任务和 HTTP 三种触发入口，以及读取结果的 HTTP API。

> 本文件为 2026-11-19 依据现有代码补写的**现状基线**，不代表目标设计；已知缺陷见文末，修复须走 change。

## Requirements

### Requirement: 步骤隔离执行

系统 SHALL 按“建库 → 拉数 → 特征 → 标签 → 训练 → 预测 → LLM 推荐 → 跟踪”顺序执行，每步独立捕获异常；单步失败 MUST NOT 阻止后续步骤运行。

#### Scenario: 某步失败

- **WHEN** 其中一步抛出异常
- **THEN** 该步状态为 `error`，其余步骤照常执行，整体状态为 `partial`

#### Scenario: 全部成功

- **WHEN** 所有步骤都成功
- **THEN** 整体状态为 `success`，每步附带结果说明

### Requirement: 触发入口

系统 SHALL 支持三种触发方式：命令行指定或自动推断交易日；工作日在配置时间（默认 15:45）定时触发；通过 HTTP 接口对最新交易日或指定日期触发。

#### Scenario: 选择周末日期

- **WHEN** 通过界面选择周六或周日运行
- **THEN** 拒绝并提示选择工作日

### Requirement: 结果查询 API

系统 SHALL 在 `/api` 前缀下提供今日推荐、历史推荐日期与明细、模型 Top 预测、跟踪表现查询接口。

#### Scenario: 查询某日推荐

- **WHEN** 请求 `/api/recommendations/date/{YYYY-MM-DD}`
- **THEN** 返回该日推荐列表，无数据时返回空列表

## Known Issues（基线缺陷，待 change 修复）

- 后端进程内置一个定时器，`scheduler.py` 又是一个，同时运行会每天执行两次；后端定时器用当天日期，不判断节假日。
- `/api/debug/db` 与流水线触发接口无鉴权，CORS 允许任意来源。
- 数据库、日志、模型路径都基于源码目录，打包后会指向只读临时目录（T-2）。
- Streamlit 数据监控页直连 SQLite，绕过 API 层。
