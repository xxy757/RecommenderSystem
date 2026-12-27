# D1 服务器基础库
## 设计确认
2026-12-23 用户明确纠正本地保存方案，「所有的股票基础数据，都保存在服务器数据库中！同花顺API采集的也是一样」。已确认存储范围，见 [S1–S3](specs/server-history/spec.md)。沿用服务器 state.db 业务采集、history_build.py:bars 和 collections 基础表口径。历史库独立使用服务器 DuckDB，避免阻塞实时库。保留旧本地文件，无新增线上推荐逻辑。
## 业务流程
```mermaid
flowchart LR
 B0[历史导入或收盘增量] --> B1{校验完整}
 B1 -->|是| B2[服务器事务入库]
 B1 -->|否| B3[退出并保留已提交日期]
```
|路径|允许|禁止|
|---|---|---|
|B1 是|完整含零条池|覆盖原始东财记录|
|B1 否|失败退出|将缺失当零|
## 数据流
```mermaid
flowchart LR
 D1[旧数据] -->|原始行情及快照| D2[服务器导入]
 D3[同花顺] -->|行情文件及按日池和天梯| D2
 D2 -->|原文与结构化行| D4[(market.duckdb)]
 D5[Go 采集] -->|实时数据| D6[(state.db)]
```
|节点|允许|禁止|
|---|---|---|
|D2|加密卷内临时文件|本机作为正式落点|
|D4|基础数据独立保存|切换 D6 发布指针|
```mermaid
sequenceDiagram
 participant S as 服务器
 participant T as 同花顺
 participant DB as 历史库
 S->>T: 请求最近交易日行情与逐日池
 T-->>S: 文件与分页
 S->>DB: 校验后提交原文及交易日记录
```
|节点|允许|禁止|
|---|---|---|
|S|读取服务器密钥|保存下载签名|
```mermaid
erDiagram
 sessions ||--o{ bars : "交易日"
 sessions ||--o{ pools : "交易日"
 sessions ||--o{ coverage : "日期与池类型"
 source_files { string path PK
 json payload }
```
|节点|允许|禁止|
|---|---|---|
|source_files|按来源路径保留原文|把采集日期当历史交易日|
## 裁定与测试矩阵
1. S1 D1 复用 history_build.py:collections 等，在服务器比对表行数及行摘要，MUST NOT 删除本地原件。集成验证旧数据。
2. S2 B1 在 server_history.py 按 bars 的最大日期增量补齐同花顺三池、龙虎榜及天梯，MUST NOT 把分页失败当完整池。测试缺页、空池和重复执行。
3. S3 D4 把原始返回保存到 source_files，MUST NOT 写入签名或改变 state.db。服务器收盘后运行一次，验证库内原文可读。无新增业务生命周期，不改模型，不引入其他服务或重试。
