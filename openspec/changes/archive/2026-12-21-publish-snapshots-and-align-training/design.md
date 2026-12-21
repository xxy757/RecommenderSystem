# D1 · 第二批数据与模型时点约束
## 设计确认
已确认本批工作。2026-12-21 用户“可以，继续推进XUE-25、XUE-24和XUE-17，还是按照之前的方式并行开发。” 依据 [D1 大纲](../define-stockadvisor-architecture/design.md)、XUE-25、24、17 与上次已确认的隔离方式。只在集成区实现并验证，不替换实际业务库、发布模型或部署。下列接口名是本批工程选择，产品确认范围不扩大。见 specs 下 snapshot-publication、pipeline、features-labels、tracking、model-training。

## 业务与数据
```mermaid
flowchart TD
 B_Q{输入完整且日期一致} -->|否| B_G[记录缺口 保留历史]
 B_Q -->|是| B_P[校验后发布独立修订]
 B_P --> B_T{真实下一交易日资料可用}
 B_T -->|否| B_N[留空 迟到再补]
 B_T -->|是| B_L[生成标签与同日跟踪]
 B_L --> B_M{具备独立训练早停留出日期}
 B_M -->|否| B_SKIP[显式跳过不可评估步骤]
 B_M -->|是| B_F[训练与留出评估]
 B_F --> B_V{存在截止日可用模型}
 B_V -->|否| B_SKIP
 B_V -->|是| B_OUT[预测并记录实际版本]
```
|判断|允许|MUST NOT|状态|
|---|---|---|---|
|B_Q|完整空集可发布，缺字段单列|失败等同零值|published / partial|
|B_T|日历相邻日|跳日或未知判负|1 / 0 / NULL|
|B_M|日期不交叉且信息按时可见|留出参与早停|skipped / evaluated|
|B_V|版本日不晚于预测日|加载未来模型|selected / skipped|

```mermaid
flowchart LR
 D_A[行情适配器] -->|证券覆盖和来源| D_P[Go 发布入口]
 D_H[历史原件] -->|按批次与日期| D_B[Python 历史构建]
 D_B -->|不可变修订| D_FILES[DuckDB 与 Parquet]
 D_B -->|同一归属与快照键| D_SQL[(SQLite 发布清单与投影)]
 D_P -->|批次与质量| D_SQL
 D_SQL -->|就绪输入| D_W[盘后 Worker]
 D_W -->|状态及批次| D_R[运行结果]
 D_C[候选与日历] -->|显式版本选择| D_T[标签跟踪与训练]
 D_W -->|交易日| D_T
 D_T -->|模型日期与评估| D_R
```
|节点|允许|MUST NOT|状态|
|---|---|---|---|
|D_SQL|同批重复读取、旧版可回退|覆盖已发布原件|published|
|D_R|汇总步骤状态|仅退出零视为业务成功|success / partial / error|
|D_C|显式选定已复核候选|静默替换旧标签|candidate|

## 调用、状态与关系
```mermaid
sequenceDiagram
 participant G as Go 调度
 participant S as 发布存储
 participant W as 盘后 Worker
 G->>S: 提交日线与各池的独立质量
 S-->>G: 日期和就绪快照号
 G->>W: 已就绪任务及版本
 W-->>G: 结构化业务结果
 G->>S: 保存批次运行结果
```
就绪判断同 B_Q，手工和定时指向同一语义。
```mermaid
stateDiagram-v2
 [*] --> staged
 staged --> published: 必需输入通过
 staged --> blocked: 证据不足
 published --> superseded: 新修订生效
 superseded --> published: 显式回退
```
|状态边|通过|MUST NOT|结果|
|---|---|---|---|
|staged|逐产物核实|部分批次冒充完整|blocked 或 published|
|回退|切回验证版本|改写旧证据|published|
```mermaid
erDiagram
 SNAPSHOT ||--o{ ARTIFACT : describes
 SNAPSHOT ||--o{ RUN : grounds
 LABEL_BATCH ||--o{ CANDIDATE : holds
```
逻辑实体关系，沿用原存储，无额外服务。

## 技术裁定与分工
1. B_Q / D_SQL。市场及历史共用 SQLite 快照清单键和发布不变量。hub_snapshots(dataset TEXT,trade_date TEXT,snapshot_id TEXT,source TEXT,available_at TEXT,quality TEXT,payload_json TEXT,PRIMARY KEY(dataset,trade_date,snapshot_id))，hub_current(dataset TEXT,trade_date TEXT,snapshot_id TEXT,PRIMARY KEY(dataset,trade_date))。字段全部非空。可见时间带时区。quality 为 complete、partial、failed；仅 complete 可切换，上一批的当前值须标明过期。dataset 为 daily_bars、limit_up、broken、limit_down、prev_limit_up 等。limit_up 的 payload_json 至少含 codes 六位代码数组，完整空数组有效。归档与导入共用协议、原子投影及可回退内容，MUST NOT 依靠文件存在判定新批次成功。Go 负责 schema；历史侧独立使用同一建表约定。地方实现由集成验证。
2. D_W / D_R。沿用 scheduler.go 与 python_worker.go，日线与非必要分笔独立。run_pipeline.py 最终输出机器可读状态。按快照、日期与任务幂等，MUST NOT 把业务 partial 当成功，未就绪只阻止依赖步骤。XUE-15 后续才全面收口旧入口。
3. B_T / D_C。标签、跟踪按交易日历的精确相邻日处理，必须先有目标日观测，未到或未知不得跨日。使用首批 candidates.csv 批次显式读切换，校验日期和标签，默认保留旧数据。旧库缺新清单时仅可把真实目标日已有涨停记录作为旧路径证据，不能以其他日期代替。MUST NOT 无确认覆盖旧标注。调用约定由 XUE-24 提供 app/repository/label_source.py 的 resolve_labels(session, start_date, end_date, as_of) 返回 dict[(日期对象,六位代码), int]，只含已可用标签。XUE-17 在 load_training_data 调用。as_of 为预测日盘后日期，每次训练固定来源。
4. B_M / B_V。使用约 70/10/20，训练段与早停段剔除目标日触及下一段的样本，保留同日横截面。最小 10 行及不足日期跳过，不复用早停作报告，MUST NOT 加载晚于 trade_date 的模型。文件名为现有版本依据，若已提供真实发布时点则额外约束，不据文件名推断当时已发布。XUE-18 的收益口径不变。
5. 只完成本批的接口、行为与测试。无自动重试、新守护进程、第三方平台、未确认写入或整目录豁免。契约与新增归属由集成区逐处审查，不让四个任务分别改门禁。

|场景|层级|断言|
|---|---|---|
|P1、P2|适配器及存储|非空到空、失败、部分、缺字段、重复、重启、回退|
|P3|跨进程|归档依赖、导出失败、partial、缺分笔|
|T1、T2|日历和源选择|长假、缺日、完整空池、迟到、拒绝跨日、候选可回退|
|M1、M2|模型|独立留出、边界隔离、无未来版本、实际训练回放|

## 集成契约裁定（D1 同范围）
- XUE-25 的资金流空值是有意的契约修订。StockQuote 的 main_net_inflow、super_large_net_inflow 仍为元，缺失由 Go 指针输出 null，TS 接受 number 或 null。money_flow_status 区分已知、部分、无值；SectorInfo 不变。保留合法零。行情、池、Worker 仅新增可选质量和运行字段，partial 与 blocked 分别显示部分完成、输入不足。契约快照版本 2026-12-21.2，只登记逐项已审查变更，服务端与客户端应一起发布和回退。
- XUE-24 的 app.utils.market_calendar 单列为无业务依赖的日历层，严禁反向访问 ORM、服务、供应商或模型。存储层仍禁止依赖其余 utils。XUE-17 只保留显式路径外的旧模型加载工具兼容性，不再由预测隐式挑最新。
- XUE-25 的历史发布写入限定到已审核的函数与表，不能把整个 history_build 放行给 hub_*。G2 校验登记的精确写入符号，移除被新发布入口替代的旧豁免。自动化反例检查未授权函数直接写相同表时仍会被拒绝。
