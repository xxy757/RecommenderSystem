# XUE-23 / XUE-24 · 第一批验收

**已在独立验收工作区完成本地验证，未合并、推送、部署或切换正式数据。** 2026-12-21。

[逐股核对页面](../../../data/history/label-review/index.html) · [标签结论](label-review.md) · [复跑说明](audit-runbook.md) · [门禁与旧债](architecture-checks.md) · [设计](design.md) · [项目大纲](https://linear.app/xxxue/issue/XUE-22)

## 工作区与数据边界

- 两个 Orca 工作区 stock-xue-23-guard、stock-xue-24-audit 以 b6abf90851ad 加用户确认的当前源码和规格快照为基准。实际会话的模型记录均为 magpie/opencode-go/deepseek-v4.1-flash，思考级别 high。验收区 stock-xue-23-24-acceptance 合并新增文件，未在用户主工作区执行应用改造。
- 未复制主工作区 .env、实际业务库、历史 DuckDB 或模型给 Pi。Git 工作树自带已跟踪的旧 app/data/stock_advisor.db，发现后从隔离工作区移出。真实库核查由协调者独立执行。SQLite 用 backup 封存含 WAL 的一致视图，DuckDB 使用静态文件副本。输入仅位于本机临时核对目录，结果位于验收区 Git 忽略的 data/history。
- 原始工作区 Git 状态保持，SQLite 主文件及 WAL、DuckDB 和原模型文件共 24 项散列匹配，89 个原业务源文件散列匹配。验收区只保留必要的交付文件和用户确认的基线，不把已存在的源码快照当作本批新增实现。

## 验收矩阵

|场景|图路径|实现|核验与结果|
|---|---|---|---|
|A1 依赖|B_G → D_GATE|tools/architecture/check.py 及三语言提取器|合法基础层、直接和间接导入、动态 TS 导入、同类新增边、未分类目录、缺失依赖。实际检查退出码符合预期|
|A2 写入与契约|D_GATE → D_LOG|manifest.json、contracts.json、runtime_guard.py、共用样例|临时 SQLite 允许真实仓储写入，拒绝未授权、跨表和只读写入。情绪事件经真实 Go 类型编解码及 TS 编译器验证。原版本改名、比例越界、空值变化被拒绝|
|L1 交易日|B_T → B_N / B_C|tools/label_audit/audit.py|覆盖长假、缺页、日期断号、空池、迟到、无翌日和模型时点。指向旧 Go 库时必需表缺失，非零退出，无成功候选|
|L2 隔离版本|D_A → D_REV|同一 CLI，tests/test_label_audit.py|全量 3,191 行与独立分页重算一致。同输入运行两次，第二次复用 la-f4ae66daf84816e2。切换窗口或补齐数据生成新版本，旧结果保留|
|G6 同步|D_LOG|OpenSpec、GitHub Actions、Linear|XUE-22、23、24 已更新并回读。原票仍在 Backlog，等待集成及正式切换。工作流未在 GitHub 触发|

## 复核证据

1. 本地门禁报告 0 新违规、0 无法检查、0 治理错误、24 条现存诊断。独立构造 32 组临时变体，6 组通过、22 组业务违规返回 2、2 组无法完成检查返回 3、2 组清单不一致返回 4。包含移除旧调用后旧债降至 23 的模拟。变化未应用到业务代码。
2. 初次复核遇到的 CSV 换行重跑、无旧日期却标跨日、误选空库成功、合法仓储延迟 flush 被拒、TS 禁止依赖漏报、无 imports 的 Go 源文件崩溃均已修正并复查。
3. Python 3.11 独立环境架构检查及 23 个门禁用例通过。项目环境 python -m pytest tests -q 为 117 项通过，含 6 项审计测试，既有日期适配器警告 30 条。Go 在 server-go 下执行 go test -race ./... 与 go vet ./... 通过。
4. Chrome 验证本地离线页面的 63 行日期变化、19 行正转负、12 月 7 日 51 条、同日差异 4 条、按代码筛选、分页、重置 3,191 条、137 条补值候选。390 像素视口无整页横向溢出。页面使用独立复算结果，非正式策略页面。
5. Mermaid CLI 成功渲染四张设计图。OpenSpec 严格结构校验与补丁预检不替代上述行为验证。

## 限制

数据状态、实际采用的模型与历史可见性还需要正式发布审计。当前门禁是指定源码与测试范围内的增量约束，不是全系统运行时授权。未将旧债或模型时点风险标为已解决。不得从本次结果直接执行覆盖、重训或交易。
