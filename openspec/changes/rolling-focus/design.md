# 滚动监控 D2
## 设计确认
已确认。[行为规格](specs/rolling-focus/spec.md) · [验证](verification.md)
2026-12-21 本会话，用户在“涨停含炸板、5日20%或10日30%、入池前补10日、SQLite + Parquet”方案后回复“按你的建议来”。范围为该方案，工程细节由实现选择。

2026-12-23 用户在 v0.4.1 交付后明确要求“哪些是涨停板，哪些是炸板，哪些是多少个交易日内累计上涨。都使用标签标记出来”。D2 确认范围为标签展示与对应筛选，复用原名单、既有留池期及交易日规则。推荐逻辑保持不变。

## 范围与非目标
只扩展现有采集、归档和分析输入。沿用鉴权、手动自选、推荐模型与调度，不新增常驻服务、自动重试、并行调度或替代数据。分钟线仅在分笔可用时聚合，历史盘口、资金、竞价等缺失资料不伪造。外部源覆盖度需实盘验证。

## 业务流程图
```mermaid
flowchart TD
 B_DAY[启动或换日恢复最近事件] --> B_CHECK{触板或收盘涨幅达标}
 B_CHECK -->|达标| B_MARK[记录实际交易日]
 B_CHECK -->|未达标或历史不足| B_TIME{仍在期限内或自选}
 B_MARK --> B_KEEP[重点采集]
 B_TIME -->|是| B_KEEP
 B_TIME -->|否| B_END[只采基础数据并保留历史]
 B_KEEP -->|有效触发| B_TAG[显示各类标签及日期]
 B_KEEP --> B_SAVE[归档可用明细]
```
|路径|允许|MUST NOT|状态|
|---|---|---|---|
|B_CHECK 是|新触发或同日重放|叠加期限|last_trigger_date|
|B_CHECK 否|缺数据或未达标|延长|原日期|
|B_TIME 是|含到期日或自选|按150截断|rolling 或 watchlist|
|B_TIME 否|已到期且无自选|删除历史|退出|

## 数据流图
```mermaid
flowchart LR
 D_SRC[腾讯和东财] -->|快照与池| D_GO[Go]
 D_THS[同花顺可选] -->|代码表| D_GO
 D_THS -->|日线文件与历史池| D_LOAD[历史导入]
 D_LOAD -->|前期基础数据| D_DB[(SQLite)]
 D_DB -->|交易日序列和触发| D_GO
 D_GO -->|日线与触发及分笔| D_DB
 D_GO -->|焦点与期限| D_API[焦点 API]
 D_API -->|触板日期及累涨规则| D_UI[列表 详情 筛选]
 D_GO -->|五档采样| D_FILE[压缩流水]
 D_FILE -->|盘口| D_PY[盘后 DuckDB]
 D_DB -->|日线和分笔| D_PY
 D_PY -->|Parquet| D_OUT[分析]
```
|节点|允许|MUST NOT|状态|
|---|---|---|---|
|D_GO|完整代码表|残页覆盖|error|
|D_PY|可用观测|填造历史|按日分区|

## 补充视图
```mermaid
sequenceDiagram
 participant S as 调度
 participant G as 采集
 participant DB as SQLite
 S->>G: 启动或换日
 G->>DB: 读取日线与触发
 DB-->>G: 恢复有效期
 S->>G: 盘中采样及盘后归档
 G->>DB: 写入实际日期数据
 S->>S: 盘后导出分析文件
```
无独立判断，日期约束同 B_CHECK。
```mermaid
stateDiagram-v2
 [*] --> 普通
 普通 --> 重点: 达标
 重点 --> 重点: 再次触发
 重点 --> 普通: 到期次日无新触发
```
|边|允许|MUST NOT|状态|
|---|---|---|---|
|进入和延长|最近达标日|滑动重复续期|rolling|
|退出|超过期限|移除自选|普通|
```mermaid
erDiagram
 HUB_DAILY_BARS {
 string trade_date PK
 string stock_code PK
 float close_price
 }
 HUB_FOCUS_SIGNALS {
 string trade_date PK
 string stock_code PK
 string reason
 }
 HUB_DAILY_BARS o|--o| HUB_FOCUS_SIGNALS : 同日同股
```
逻辑关联，盘中可先有触发。无判断边。

## 技术决策
1. B_CHECK 用 calendar.go:Calendar.IsTradingDay 跳过休市日，D+10 含当天终点。涨幅按当日收盘相对 N 个交易日前未复权收盘计算，窗口缺日 MUST NOT 跨缺口推算。触板盘中生效，涨幅收盘判断。
2. D_DB 以 hub_focus_signals 的交易日和代码去重。历史从 hub_limit_pools、daily_limit_up 和 hub_daily_bars 恢复，MUST NOT 使用未来数据。共享 SQLITE_PATH，旧文件不删除。
3. D_API 沿用 router.go:handleFocusList 鉴权与列表，增加 last_trigger_date、expires_on、trigger_reason。自选独立，MUST NOT 用历史标签冒充当日涨停。
4. D_FILE 只保存池内有效快照，盘后导出分笔与分钟聚合，原 sqlite.go:GetFocusTicks 仍可读。MUST NOT 把缺失数据当全量验收。
5. D_SRC 代码表分页失败返回 error，MUST NOT 写入部分清单。可选同花顺密钥用于代码表和历史补采，缺少密钥时保留现有源。

6. D_SRC 盘中复现清单、行业、概念连续 EOF，原共享熔断连带阻断涨停与分笔。eastmoney.go:doJSON 保留统一请求间隔，按清单板块、涨跌停与异动、分笔分别记录失败，MUST NOT 因清单失败跳过其余两类。

7. B_TAG、D_UI 复用 indicators/rolling.go:EvaluateRolling，对每类保留有效窗口内最近的 last_limit_up_date、last_broken_date、gain_triggers。保留 trigger_reason 及 expires_on 含义，MUST NOT 以最新原因覆盖其他有效信号。客户端用同一组标签驱动筛选，历史触板注日期，累涨只标门槛。缺少触板证据时 MUST NOT 靠板高推断。复盘只为已有归档行匹配截至所选日期的信号，不改变名单。

## 测试矩阵
|场景|层级|断言|
|---|---|---|
|S1|Go 存储和采集|触板、重启、延期、过期、自选、超150|
|S2|Go 规则|阈值、缺日、节假日、未来隔离|
|S3|文件和数据库|分笔和五档、历史补采、Parquet 回读|
|S5|Go、客户端|多原因、同日去重、跨日留存、过期、复盘与筛选一致|
|S4|HTTP 和配置|分页残缺、共享路径|

## 本地运行与数据口径
使用项目 Python 环境安装 requirements.txt。Go 服务启动时会在共享库创建 hub_* 表。默认从根目录或 server-go 启动均指向项目 data/stock_advisor.db。显式 HUB_DB_PATH 优先，建议用绝对路径。原 server-go/data/stock_advisor.db 仍保留，不会自动合库。启动前可在 .env 设置 HITHINK_API_KEY，以启用[同花顺股票清单](https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/meta/tickers-list.md)。该接口没有个股资金流，启用后不能将缺失的资金流字段解释为真实零流入。

普通股票按默认 60 秒获取腾讯批量快照，只保留最新一帧和盘后日线。重点股五档默认 5 秒采样。分笔每轮轮询 6 只，每只最多取最近 300 条，盘后每只再请求最多 5000 条。自选保持独立。盘中临时查看其他股票不纳入持续采集。已有环境变量优先于默认值。

在仓库根目录执行以下命令，日期换成已收盘的交易日。先启动一次 Go 初始化表，导入后重启或等下一次换日重建名单。首次在线导入需要账号权限和下载额度，下载[全市场日线文件](https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/market-dumps.md)后提取最近所需交易日，再分页补涨停和炸板记录。离线导入只补日线。两种导入方式选一种。
```sh
.venv/bin/python focus_archive.py --date 2026-12-18 --bootstrap
.venv/bin/python focus_archive.py --date 2026-12-18 --history /path/to/daily-k.parquet
```

- 默认读最近 21 个可用交易日，覆盖 D-10 到 D 的触发和这些触发之前的 10 日。实际窗口以交易日历为准。日线不复权，除权事件可能影响阈值判断。交易日沿用现有日历，必要时通过 HUB_HOLIDAY_FILE 补休市日。
- 配置见 [.env.example](../../../.env.example)。HUB_FOCUS_DAYS 控制续期，HUB_SHORT_DAYS、HUB_LONG_DAYS 和对应 GAIN_PCT 控制涨幅。涨幅由日线重算，历史触板按原日期恢复。
- 调用已鉴权 GET /api/v1/focus，检查 tags 含 rolling 的记录及触发信息。trigger_reason 取 limit_up、broken、gain_5d 或 gain_10d，天数跟随配置。同日触板与涨幅并存时优先展示触板。
- SQLite 保存触发、日线、分笔和原业务表。五档按采样批次追加到库旁 focus/YYYY-MM-DD/books.jsonl.gz。15:45 调度的 Python Worker 在推荐前导出同目录 Parquet，可单独运行 `.venv/bin/python focus_archive.py --date 2026-12-18`。daily、books、ticks、minutes 只在有对应数据时生成。保留原始流水和 SQLite 分笔供回放，不自动删除。
- 分钟数据来自已取得的分笔。历史盘口缺口、分笔漏采和源端同秒相同成交无法靠聚合恢复。现有推荐模型未改变训练样本或标签。

## D2.1 设计确认
2026-12-23 本会话用户明确修改上一版可选过滤方案，「我们的焦点票，把st都排除」。已确认范围为焦点成员，见 [S6](specs/rolling-focus/spec.md)。沿用 D1 的采集、换日及持久化流程，无新增外部交互或生命周期。D2.1 为防止清单被替换后 S6 失效，保留当日 ST 代码。
```mermaid
flowchart LR
 B_IN[实时或回放候选] --> B_ST{已识别 ST}
 B_ST -->|是| B_SKIP[排除焦点]
 B_ST -->|否| B_KEEP2[保留原资格]
```
|路径|允许|MUST NOT|
|---|---|---|
|B_ST 是|排除含自选及滚动的 ST|删除自选或原始行情|
|B_ST 否|沿用原筛选|缺名称推断为 ST|
```mermaid
flowchart LR
 D_L[清单与行情及市场池] -->|名称| D_ST[实时焦点筛选]
 D_L -->|替换前的 ST 代码及上海日期| D_R[同日归档] -->|名称| D_P[回放筛选]
 D_ST -->|合格成员| D_LIST[焦点列表]
 D_P -->|合格成员| D_LIST
```
|节点|允许|MUST NOT|
|---|---|---|
|D_ST|按代码排除|按需查股重新入池|
|D_P|使用当日证据|套用未来名称|

1. B_ST、D_ST 用 model/limit_rules.go:IsSTStock，store/hot.go:rebuildFocusLocked 统一过滤，MUST NOT 通过自选、分笔或按需查询绕过。单独查行情不改变资格。
2. D_P 在 store/replay.go:GetFocusListByDate 使用同日池及同日清单，MUST NOT 删除原始记录。仅实施 S6，不增加任务、重试或外部存储。

测试矩阵见 [验收](verification.md)。

3. D_R 在 store/universe.go:SaveUniverse 替换清单的同一事务保留 hub_st_daily，MUST NOT 跨日期套用或在回滚时丢失旧清单。S6 增补检查换日后仍排除。
```mermaid
erDiagram
 hub_stock_universe ||..o{ hub_st_daily : "替换前按上海日期保留 ST"
 hub_stock_universe {
 string code PK
 string name
 string updated_at
 }
 hub_st_daily {
 string trade_date PK
 string code PK
 }
```
|节点|允许|MUST NOT|
|---|---|---|
|hub_st_daily|同日同码一次|推断无记录者为 ST|
