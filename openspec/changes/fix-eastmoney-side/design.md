## Context
[盘中对照](../../../docs/research/2026-12-24-feed-test/README.md)与 AKShare stock_intraday_em.py 的 f55 字典支持校正。
## Goals / Non-Goals
只修方向，不新增状态、重试、存储或回填。无跨模块协议或实体变更。
## Decisions
D1 在 server-go/internal/provider/eastmoney.go 的 FetchStockTicks 解析 f55。MUST NOT 反转通达信或改动金额、手数和大单判定。
```mermaid
flowchart LR
 A[有效分笔] --> B{方向码}
 B -->|1| S[卖出 S]
 B -->|2| C[买入 B]
 B -->|其他| N[中性 N]
```
|节点|允许|禁止|
|---|---|---|
|B|1→S、2→B、其他→N|未知值计入买卖|
```mermaid
flowchart LR
 E[东财] -->|分笔 f55| P[解析方向]
 P -->|FocusTick.Side| H[大单统计]
 P -->|分笔明细| D[归档]
```
|节点|允许|禁止|
|---|---|---|
|P|新读取的分笔|批量翻转存量数据|

## 设计确认
v1 已确认。本次对话在展示映射对照后用户要求“先把东方财富的买卖方向问题修复了”。范围见[规格](specs/eastmoney-side/spec.md)。
## Risks / Trade-offs
历史样本只有旧解码值，复测须标注重建。
