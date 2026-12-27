# StockAdvisor 系统架构与数据流

> **权威入口（2026-12-21）**：[D1 架构阅读版](../openspec/changes/define-stockadvisor-architecture/overview.html) · [代码审查](../openspec/changes/define-stockadvisor-architecture/review.md) · [架构门禁清单](../tools/architecture/manifest.json)（契约版本 `2026-12-21.3`） · [Linear 项目大纲 XUE-22](https://linear.app/xxxue/issue/XUE-22)。

---

## 一、五层模块化架构与依赖方向

系统采用**模块化单体 + 严格单向依赖**设计：上层可消费下层能力，下层绝不反向依赖上层；即使完全关闭未来 Agent 层，采集、指标、看盘、复盘与推荐仍可独立稳定运行。

```mermaid
flowchart TB
    L5["第五层 · 产品交互层<br/>client-macos (Tauri v2 · 实时/复盘隔离)"]
    L4["第四层 · Agent 智能研究层（规划中 · 独立隔离域）<br/>只读筛选 · 记忆 · 交割单行为学习"]
    L3["第三层 · 量化研究与策略层<br/>Python app/ml · app/services (--from-hub) · DuckDB 回放"]
    L2["第二层 · 纯计算指标与监控规则层<br/>Go internal/indicators · Python app/indicators<br/>(market.sentiment.v1/v2 · focus.rolling.v1)"]
    L1["第一层 · 基础数据层<br/>Go provider / engine / store (SQLite WAL + 版本化快照 + LUKS2)"]

    L5 -->|REST / WS + Bearer Token| L1
    L5 -->|读取已发布版本指标| L2
    L4 -.->|只读工具契约| L1 & L2 & L3
    L3 -->|时点对齐只读| L1 & L2
    L1 -->|OverviewInputs / RollingInputs| L2
```

### 核心不变量（由 `tools/architecture/check.py` 自动守护）

| 门禁 | 约束内容 |
|---|---|
| **G1 依赖方向** | `internal/store` 零 `provider`/`indicators` 依赖；`internal/indicators` 与 `app/indicators` 仅依赖值类型与交易日历，无网络/SQL/时钟；`app.utils.market_calendar` 零业务依赖 |
| **G2 写入归属** | 每张业务表与文件写入严格登记到精确函数符号；`hub_*` 归属 Go `internal/store`（及经审定的历史发布符号）；Python `--from-hub` 使用 `?mode=ro` 只读访问 |
| **G3 契约与公式** | 守护 Go `model.*`、Python ORM/Schema、TS `types/api.ts` 以及 `go.formula.market.sentiment.v1/v2` 双公式与共享 WS 样本单位 |
| **G4 时序与复盘隔离** | T+1 严格按交易所日历判定（缺数留空不跨日）；70/10/20 三段切分剔除跨段标签；预测禁加载未来模型；历史复盘与 `readonly=true` 零刷新/写库副作用、零实时回落 |
| **G5 研究隔离** | 静态禁止非授权层导入外网/大模型 SDK，临时 SQLite 运行时探针验证越权写与只读连接拒绝 |
| **G6 发布与状态** | 快照区分 `complete`/`partial`/`failed` 与完整空池；业务 `partial` 不映射为 `success` |

---

## 二、方案 A 生产部署与数据流（`voice-screen` + 本地 Mac）

```mermaid
flowchart LR
    SRC[同花顺 / 腾讯 / 通达信 / 东财] -->|股票清单、盘口、分笔与异动| GO["voice-screen · Docker svc-hub<br/>(FROM scratch · garble 混淆 · 无 shell)"]
    TH[同花顺历史接口] -->|行情、三池与天梯| H[服务器历史采集命令]
    H -->|基础表和返回原文| HD[(加密卷 db/history/market.duckdb)]
    GO --> VAULT[("LUKS2 加密卷 /mnt/svc-vault<br/>db/state.db · backups/ · logs/hub.log · config/runtime.cfg")]
    GO -.->|"仅 127.0.0.1:18080"| TUN["SSH 加密隧道<br/>./deploy/tunnel-mac.sh"]
    TUN --> MAC_UI["Mac Tauri 客户端<br/>http://127.0.0.1:8080"]
    VAULT -->|"./deploy/sync-to-mac.sh"| MAC_PY["Mac 本地 Python 流水线<br/>run_pipeline.py --from-hub<br/>特征 / 训练 / 预测 / DeepSeek / T+1 跟踪"]
```

- **[焦点实时刷新](../openspec/changes/refresh-focus-live/design.md)** 盘中全市场 6 秒、焦点盘口 2 秒、沪深分笔每秒最多 22 只。列表走 `focus_updates`，选中详情走 `focus:代码`。同花顺提供股票清单，历史库单独采集。
- **单调度收口（XUE-15）**：Go `internal/scheduler` 为唯一调度入口；FastAPI 内置调度默认关闭（`ENABLE_EMBEDDED_SCHEDULER=false`），旧 `scheduler.py` 已废弃。
- **冷启动秒级恢复**：`hub_stock_universe` 持久化全市场股票代码表，容器重启约 36ms 恢复 5,587 只股票扫描，严格保留资金流 `NULL` 与真实 `0` 的区别。
- **盘后热备与日志**：15:15 盘后归档后自动执行 SQLite `VACUUM INTO` 一致性热备至加密卷 `backups/`（默认保留 14 天）；完整结构化 JSON 日志轮转写入加密卷 `logs/hub.log`（`docker logs` 静默）。

---

## 三、Python 盘后 8 步流水线（本地研究与推荐）

在本地 Mac 上对同步回来的 SQLite 快照运行 `run_pipeline.py --from-hub` 时，按依赖隔离执行以下 8 步（单步失败只阻断其下游依赖并如实上报 `partial`/`error`）：

1. **Step 0 (`init`)**：初始化业务表结构。
2. **Step 1 (`fetch`)**：`--from-hub` 模式下经 `app/repository/hub_source.py` 只读复用 Go 中台当日涨停池与情绪快照（零 AKShare 调用；中台缺数时显式报错不静默回落）。
3. **Step 2 (`features`)**：计算无未来信息的个股特征写入 `stock_features`。
4. **Step 3 (`labels`)**：按真实交易所日历校验精确下一交易日涨停名单，支持 `STOCK_LABEL_BATCH` 显式版本切换，缺资料留空待补。
5. **Step 4 (`train`)**：按日期累计边界切分 ~70% 训练 / 10% 早停 / 20% 独立留出集，剔除跨段标签，产出带日期版本模型 `models/model_YYYYMMDD.pkl`。
6. **Step 5 (`predict`)**：严格选择版本日不晚于 `trade_date` 的合格模型，禁止加载未来模型。
7. **Step 6 (`llm`)**：汇总市场概况与 Top 候选调用 DeepSeek 生成结构化推荐理由。
8. **Step 7 (`track`)**：按交易日历精确次日行情跟踪昨日推荐表现并写入 `track_results`。

---

## 四、当前已验证基线

- **架构防漂移门禁（`2026-12-21.3`）**：`violation=0, governance=0, unable=0, info=0, debt=16`（已永久清零 `store -> provider` 三条旧债），运行时探针全通过。
- **自动化测试**：Python **211 passed**；Go 全包 `go test -race ./...` + `go vet ./...` 通过；前端 `tsc --noEmit` + `vite build` + 真 Chrome CDP **6/6 复盘隔离场景**全通过。
- **线上实测（`voice-screen`）**：`FROM scratch` 混淆镜像 `35.8 MB`、LUKS2 加密卷、`hub_stock_universe` 36ms 重启恢复、实盘 5,586 只实时行情与 `market.sentiment.v2` 正常产出、本机隧道与热备同步跑通。
