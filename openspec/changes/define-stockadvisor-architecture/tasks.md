# 实施次序与回退

[项目总纲 XUE-22](https://linear.app/xxxue/issue/XUE-22) · [设计](design.md) · [代码审查](review.md)

## 1. 设计与审查交付
- [x] 1.1 G1–G6 盘点实际读写路径、旧规格及 Linear 存量，记录事实和待验项。
- [x] 1.2 G4 核对 T+1 日期、市场数据覆盖与历史筛选样例。
- [x] 1.3 G6 在 Linear 建立大纲及后续任务，回读父子关系和原有任务状态。

## 2. 第一批 · 日期与契约，可并行准备

2026-12-21 用户已确认第一步的两项并行工作，见[独立验收](../archive/2026-12-21-enforce-boundaries-audit-labels/verification.md)。2.1 只覆盖审计与候选，旧读路径继续使用。其余阶段未批准实施。每个变更先更新所影响的正式行为规格，使用独立开发任务收敛。
- [x] 2.1 [XUE-24](https://linear.app/xxxue/issue/XUE-24) G4a 先按交易日历做标签及跟踪影响清单，冻结旧批次。验证补齐后无跨日。回退仅切回原批次。
- [x] 2.2 [XUE-23](https://linear.app/xxxue/issue/XUE-23) G1–G6 建依赖及写入清单，用一正一反样例证明检查有效。旧债逐项登记，不因误报关闭所有检查。
- [x] 2.3 [XUE-25](https://linear.app/xxxue/issue/XUE-25) G2 / G6 先实现快照、质量与发布契约，再接 [XUE-15](https://linear.app/xxxue/issue/XUE-15) 收口调度。按独立批次验证重跑、缺页、半成品和回退。

2026-12-21 [第二批](../archive/2026-12-21-publish-snapshots-and-align-training/verification.md)已推进 XUE-25、XUE-24 精确日期读路径与 XUE-17。XUE-15 全面复用、XUE-18 至 21 仍独立待办。

## 3. 第二批 · 指标、复盘和容量
2026-12-21 [第三批](../archive/2026-12-21-unify-hub-indicators-replay/verification.md)已完成 XUE-15 统一调度与数据复用、XUE-26 独立版本化指标与滚动规则统一、XUE-28 复盘与实时查询彻底隔离，集成于 `master` 并通过架构门禁 `2026-12-21.3` 与真浏览器 6 项复盘验证。
- [x] 3.1 [XUE-26](https://linear.app/xxxue/issue/XUE-26) G3 依赖 2.2、2.3。迁出情绪计算与监控规则，双算跨端对账，新版缺数与真实零分离，回退默认版本。
- [x] 3.2 [XUE-28](https://linear.app/xxxue/issue/XUE-28) G4b 在查询契约确定后与 3.1 并行。验证切日、切股、断线、旧回包、实时恢复，保留原展示入口。
- [ ] 3.3 [XUE-27](https://linear.app/xxxue/issue/XUE-27) G2 / G6 先离线分档，再按真实交易日测试。分别给出完整性分母与资源峰值，按证据决定 XUE-13、14、16 的部署及备源方案。不可用数据明确降级。

## 4. 研究与独立助手
- [ ] 4.1 G4c 在 2.1、2.3 后推进 XUE-17 至 XUE-21。先修模型可见时间、样本和成交定义，再验证新特征与推荐对照。旧版可单独复算。
- [ ] 4.2 [XUE-29](https://linear.app/xxxue/issue/XUE-29) G1b / G5a 在只读契约稳定后做查数、追问、临时计算与记忆隔离。移除助手后基础业务仍可独立使用。
- [ ] 4.3 [XUE-30](https://linear.app/xxxue/issue/XUE-30) G5b 在取得样本授权且独立评估成立后再研究交易行为、模仿、蒸馏和多角色候选。不合格候选留在实验区。

## 5. 每批验收
- [ ] 5.1 G6b 核对变更、实现、测试报告、迁移与回退证据。更新 XUE-22 及相关票据。不能从设计完成推断上线。
