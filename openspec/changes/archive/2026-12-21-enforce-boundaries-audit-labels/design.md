# 第一批 D1 · 架构检查与标签审计
已确认第一批范围。2026-12-21 本会话用户“可以，先按你的建议做第一步，两项并行推进”，随后指定 Orca 调度 Pi + OpenCode DeepSeek high，复制当前源码与规格快照，排除密钥和真实库，保留原工作区。依据 [项目设计](../define-stockadvisor-architecture/design.md) G1–G6 与 [审查](../define-stockadvisor-architecture/review.md) R01。确认仅覆盖两项，生产切换及其余 D1 提案待议。

[检查入口与历史例外](architecture-checks.md) · [标签核对结果](label-review.md) · [审计命令](audit-runbook.md) · [验收记录](verification.md)

## 范围与业务流程
```mermaid
flowchart TD
 B_START[同一源码与规则版本] --> B_G{架构检查}
 B_G -->|已有且在具体清单中| B_DEBT[显示旧债]
 B_G -->|新增违规或无法检查| B_FAIL[报告定位并非零退出]
 B_G -->|合法| B_PASS[通过]
 B_START --> B_T{日历存在真实下一交易日且数据完整}
 B_T -->|是| B_C[按涨停池成员重算]
 B_T -->|否| B_N[保留未知并说明原因]
 B_C --> B_OUT[独立候选与影响清单]
 B_N --> B_OUT
```
|节点|允许|MUST NOT|状态|
|---|---|---|---|
|B_G|有边界的历史例外|整目录放行或跳过缺工具|通过或失败|
|B_T|成功空集可判负|缺翌日跳到下一个有数日|0、1 或 NULL|

## 数据流
```mermaid
flowchart LR
 D_SRC[源码与规则清单] -->|依赖和写入证据| D_GATE[本地与 CI 检查]
 D_GATE -->|定位与例外| D_LOG[检查报告]
 D_DB[SQLite 只读快照] -->|旧标签与跟踪| D_A[离线审计]
 D_H[DuckDB] -->|日历和每日池覆盖| D_A
 D_A -->|按证券和样本日对照| D_REV[新候选版本]
 D_REV -->|汇总与明细| D_LOG
```
|节点|允许|MUST NOT|状态|
|---|---|---|---|
|D_GATE|临时库验证写入|使用真实密钥或连生产|offline|
|D_REV|单独目录保留输入标识与候选|回写原标签或重训|candidate|

## 调用与数据关系
```mermaid
sequenceDiagram
 participant C as 协调者
 participant P as 两个独立工作区
 participant V as 本地验证
 C->>P: 同版本源码、规格与不同写入白名单
 P-->>C: 检查和审计工具、模拟测试
 C->>V: 检查差异并对隔离库复算
 V-->>C: 反例、真实计数及原数据不变证据
```
无独立分支。一次性命令没有常驻生命周期。
```mermaid
erDiagram
 AUDIT_VERSION ||--o{ CANDIDATE : contains
 CANDIDATE ||--o| DIFFERENCE : flags
```
仅逻辑关系。候选以版本、样本日和代码定位，未引入正式表。

## 裁定和测试矩阵
1. B_G，XUE-23 在 tools/architecture 检查语言依赖、写入归属和契约变更。MUST NOT 以纯文本命中作为全部证据。检测直接、间接和旧债新增。合法与违规样本验证退出码、定位和原因。G3–G6 的业务发布、未来 Agent 运行时仅检查本批可验证的边界，不提前宣称全量验收。
2. B_T，XUE-24 以 sessions 和 coverage 判定 T+1。MUST NOT 用 app/utils/trade_date.py:get_next_trading_day 的有数日当真值。完整空池、缺页、长假、未来隔离、重复导入和补齐均用临时样本验证。
3. D_REV，审计 stock_features、track_results 及可核实的训练和预测关联。MUST NOT 推断真实训练成员或改写旧库。与独立计算交叉核对，恢复使用原批次无需数据库回滚。
4. D_GATE 与 D_A 不互相导入。只做已确认路径，不引入新服务、自动降级、缓存或调度；临时脚本不读取凭据。旧模型与生产流水线保持不变。

|测试|层级|断言|
|---|---|---|
|A1/A2|结构及临时库|新增违规失败、精确历史例外、合法变更与运行时写入边界|
|L1/L2|样本与真实数据|目标日、覆盖、逐行差异、幂等、原始数据校验|
