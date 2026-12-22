# 设计与流程
## 设计确认
D1 已确认范围为 2026-12-22 Orca 交接后的 v0.4.1 三项方案及早盘故障修复，用户原话“这三项都执行吧”“检查一下那个bug是什么，然后修复”。[规格](specs/hub-result-sync/spec.md)。
## 范围与非目标
只按本次流程实现。沿用既有模型、表结构语义、交易日和权限，不增加后台同步、重试、缓存或额外服务。没有新增业务实体关系或生命周期。

## 业务流程图
```mermaid
flowchart LR
 B_START[Mac 手动同步] --> B_CHECK{来源与导入成功}
 B_CHECK -->|否| B_STOP[停止并保留旧数据]
 B_CHECK -->|是| B_SHOW[查看历史荐股和回测]
 B_CHECK -->|补历史后重启| B_GAIN[查看并筛选累涨]
```
|节点|允许|禁止|状态|
|---|---|---|---|
|B_CHECK|完整读取后事务提交|MUST NOT 用空结果覆盖|COMMIT 或 ROLLBACK|

## 数据流图
```mermaid
flowchart LR
 D_LOCAL[本地推荐库] -->|四表展示字段| D_PACK[Mac 导出]
 D_DATA[同花顺历史] -->|日线 触板 公司行动| D_PACK
 D_PACK -->|SSH 数据流| D_DB[加密卷 SQLite]
 D_DB -->|结果与滚动输入| D_GO[Go]
 D_GO -->|鉴权查询及行情广播| D_APP[桌面端]
```
|节点|允许|禁止|状态|
|---|---|---|---|
|D_PACK|指定列|MUST NOT 上传密钥模型或策略|只读源|
|D_GO|有效窗口|MUST NOT 推断缺日涨幅|gain_triggers|

## 补充视图
```mermaid
sequenceDiagram
 participant M as Mac
 participant H as Hub
 participant A as 桌面端
 M->>H: SSH 导入并备份原库
 H-->>M: 事务结果
 A->>H: 查询及订阅
 H-->>A: 结果及焦点行情
 A->>H: 断开
 H->>H: 互斥移除客户端并关闭通道
```
|节点|允许|禁止|状态|
|---|---|---|---|
|H|已订阅且在线|MUST NOT 关闭后发送|断开|

## 技术决策
1. D_PACK 按 recommendations、model_predictions、track_results、backtest_daily 的展示字段做一致快照，MUST NOT 携带其他本地业务表。补最近 25 日仅填缺口，MUST NOT 发布伪造的盘后完成标记。
2. B_GAIN 沿用 indicators/rolling.go:EvaluateRolling，保留 trigger_reason 独立显示窗口内各规则最近 gain_triggers 和 expires_on，MUST NOT 因同时触板丢失涨幅。
3. H 沿用 api/ws.go:Broadcast，读锁覆盖非阻塞发送，MUST NOT 在移除后发送。
4. H 部署沿用 deploy/build-and-deploy.sh 的 garble 混淆与 cmd/server/main.go:setupLogger 的 debug.SetCrashOutput。MUST NOT 使用抑制崩溃输出的 -tiny。S3 通过独立进程验证日志。
5. D_APP 在 HUB_ENABLE_WORKER=false 时显示 disabled 并按已选推荐日读取预测。MUST NOT 在采集端拉起 Python。初次股票池请求等待 tokenLoaded。

## 测试矩阵
|场景|层级|断言|
|---|---|---|
|S1|SQLite/API|四表数量、两档费率、失败保持原库|
|S2|Go/桌面|双条件、日期、筛选和缺日|
|S3|Go|旧版复现和修复后并发断开|
