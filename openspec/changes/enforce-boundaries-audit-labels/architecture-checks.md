# XUE-23 · 架构检查的运行与维护

[Linear](https://linear.app/xxxue/issue/XUE-23) · [本地入口](../../../tools/architecture/check.py) · [工作流](../../../.github/workflows/architecture.yml) · [规则清单](../../../tools/architecture/manifest.json) · [测试](../../../tests/test_architecture.py)

**通过表示在已检查范围内未引入新违规。** 初始基线仍有 24 条旧债诊断。CI 配置只有随完整源码推送后才由 GitHub 执行；是否设为必过另由仓库分支规则决定。

## 本地运行

从验收区根目录运行。使用项目 Python 环境，按 server-go/go.mod 选 Go，在 client-macos 根据锁文件安装 TypeScript。门禁依赖 Python 的 SQLAlchemy，测试还依赖 pytest。业务回归另需 requirements.txt。

```sh
.venv/bin/python tools/architecture/check.py
.venv/bin/python tools/architecture/check.py --json
.venv/bin/python -m pytest -q tests/test_architecture.py
```

退出码 0 为可通过，2 为新增违规，3 为解析、环境或运行时验证无法完成，4 为治理清单不一致。例如缺少 TypeScript 不能当成无问题。--no-runtime 仅供快速静态排查，不用于最终验收。JSON 的 diagnostics 包含规则、定位、依赖链、责任票及退出提示，runtime 供检查允许和拒绝记录。

## 已覆盖的规则

|范围|当前检查|明确边界|
|---|---|---|
|G1 依赖方向|Python AST、Go 包图与语法树、TypeScript 编译器。对登记的分层规则做直接和传递检查，新增边连接到旧违规链也应失败|依赖图不等同任意运行时动态导入图。生成物、第三方依赖、测试和工具自身不在业务目录规则内|
|G2 写入权|识别声明范围内的 SQL、ORM、文件写入。临时 SQLite 验证仓储写入、无权写入、跨表写入和只读连接|运行时探针只验证临时样本，不会改变正式服务权限。未解析的动态 SQL 需单独审查|
|G3 接口与公式|冻结 Go 模型、Python ORM 及响应模型、TS 公开类型、情绪公式。检查字段移除、键和类型变化、必填与空值变化|没有为全部业务字段证明数值语义，未覆盖所有动态响应、SQL 迁移和 WS 事件|
|G4 时间|检查部分数据库日期查找、隐式最新模型调用，配合独立 T+1 审计|完整可见时间、生产训练和模型选择分别对接 XUE-17、24、25|
|G5 研究隔离|限制基础模块访问 Agent、外部 SDK 和未授权写入|本批没有创建研究助手沙箱|
|G6 变更同步|检查规则、例外、契约版本、规格入口与责任票引用|不在线改 Linear，也不能代替审核或真实发布验证|

## 共用事件的双端验证

[情绪事件固定样本](../../../tools/architecture/samples/sentiment_ws_sample.json) 为合成资料。使用临时 Go 测试反序列化真实 wsEnvelope 和 model.SentimentPoint，再用真实 TypeScript 编译器验证同一数据满足 WSEnvelope<SentimentPoint>。另测两端改名、炸板率错误放大、情绪分越界。JSON 样例只能保护这一类事件及已声明字段，不能推断所有实时消息都符合语义。

## 旧债如何减少

1. 出现违规时先看依赖链中新增的边，检查能否使用上游接口或共享值类型。禁止用整目录豁免、忽略检查失败或直接刷新快照解决问题。
2. 迁移某一职责后，删除对应例外和不再存在的基线边，重跑全门禁和同类反例。旧债清单内有具体文件、符号或依赖、责任票与退出条件。不能把旧边的豁免扩展到新调用点。
3. 公开契约确需不兼容变更时，先更新 OpenSpec、版本、共用样本与迁移方案，随后审阅 contracts.json 差异，最后同步 XUE-22 和对应票。更改检查器或基线本身需要独立审阅。
4. 本次在临时源码副本中模拟去掉隐式最新模型调用，原有诊断从 24 降为 23。仅为门禁灵敏度实验，不代表已解决 XUE-17。正式版本仍报告以下旧债。

|规则|文件与位置|诊断对象|退出责任票|
|---|---|---|---|
|G1-PY-UTILS|app/utils/trade_date.py:13|app.utils.trade_date -> app.models.orm|[XUE-24](https://linear.app/xxxue/issue/XUE-24)|
|G1-PY-API|app/api/debug.py:2|app.api.debug -> app.repository|[XUE-29](https://linear.app/xxxue/issue/XUE-29)|
|G1-PY-API|app/api/debug.py:3|app.api.debug -> app.models.orm|[XUE-29](https://linear.app/xxxue/issue/XUE-29)|
|G1-PY-API|app/api/predictions.py:10|app.api.predictions -> app.repository|[XUE-29](https://linear.app/xxxue/issue/XUE-29)|
|G1-PY-API|app/api/predictions.py:11|app.api.predictions -> app.repository.prediction_repo|[XUE-29](https://linear.app/xxxue/issue/XUE-29)|
|G1-PY-API|app/api/predictions.py:41|app.api.predictions -> app.models.orm|[XUE-29](https://linear.app/xxxue/issue/XUE-29)|
|G1-PY-API|app/api/recommendations.py:11|app.api.recommendations -> app.repository|[XUE-29](https://linear.app/xxxue/issue/XUE-29)|
|G1-PY-API|app/api/recommendations.py:12|app.api.recommendations -> app.repository.recommendation_repo|[XUE-29](https://linear.app/xxxue/issue/XUE-29)|
|G1-PY-API|app/api/recommendations.py:13|app.api.recommendations -> app.repository.sentiment_repo|[XUE-29](https://linear.app/xxxue/issue/XUE-29)|
|G1-PY-API|app/api/tracking.py:10|app.api.tracking -> app.repository|[XUE-29](https://linear.app/xxxue/issue/XUE-29)|
|G1-PY-API|app/api/tracking.py:11|app.api.tracking -> app.repository.track_repo|[XUE-29](https://linear.app/xxxue/issue/XUE-29)|
|G1-GO-STORE|server-go/internal/store/hot.go:12|store -> provider|[XUE-26](https://linear.app/xxxue/issue/XUE-26)|
|G1-GO-ENGINE|server-go/internal/engine/collector.go:14|engine -> provider|[XUE-26](https://linear.app/xxxue/issue/XUE-26)|
|G1-GO-ENGINE|server-go/internal/engine/collector.go:15|engine -> store|[XUE-26](https://linear.app/xxxue/issue/XUE-26)|
|G1-GO-API|server-go/internal/api/router.go:14|api -> engine|[XUE-29](https://linear.app/xxxue/issue/XUE-29)|
|G1-GO-API|server-go/internal/api/router.go:16|api -> provider|[XUE-29](https://linear.app/xxxue/issue/XUE-29)|
|G1-GO-API|server-go/internal/api/router.go:18|api -> worker|[XUE-15](https://linear.app/xxxue/issue/XUE-15)|
|G2-WRITE-TABLE|focus_archive.py:57|focus_archive:import_history · hub_daily_bars|[XUE-25](https://linear.app/xxxue/issue/XUE-25)|
|G2-WRITE-TABLE|focus_archive.py:76|focus_archive:import_pools · hub_focus_signals|[XUE-25](https://linear.app/xxxue/issue/XUE-25)|
|G2-WRITE-TABLE|history_build.py:266|history_build:sync · hub_daily_bars|[XUE-25](https://linear.app/xxxue/issue/XUE-25)|
|G2-WRITE-TABLE|history_build.py:272|history_build:sync · hub_adjustments|[XUE-25](https://linear.app/xxxue/issue/XUE-25)|
|G2-WRITE-TABLE|history_build.py:278|history_build:sync · hub_focus_signals|[XUE-25](https://linear.app/xxxue/issue/XUE-25)|
|G4-PY-IMPLICIT-MODEL|app/ml/predictor.py:41|app.ml.predictor:predict_for_date|[XUE-17](https://linear.app/xxxue/issue/XUE-17)|
|G4-PY-IMPLICIT-MODEL|app/ml/trainer.py:379|app.ml.trainer:load_model|[XUE-17](https://linear.app/xxxue/issue/XUE-17)|
