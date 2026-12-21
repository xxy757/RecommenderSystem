# StockAdvisor 整改 TODO 总览

> 2026-12-21 · [v0.4.0 XUE-20 组合双基准回测与 A/B 对照验收](../../openspec/changes/archive/2026-12-21-add-portfolio-backtest-and-ab-eval/verification.md) · 架构门禁升级至 `2026-12-21.6`（`violation=0, info=0, debt=16`），完成 Python/Go/macOS 客户端全链路交付与历史 20 日实证对账。

> 2026-12-21 · [v0.3.1 分时与 320 日 K 线验收](../../openspec/changes/archive/2026-12-21-add-kline-minute-and-ui-polish/verification.md) · [第四批 v0.3.0 XUE-16/27/18/19 验收](../../openspec/changes/archive/2026-12-21-stabilize-hub-and-quant-filters/verification.md) · 已上线 `voice-screen` 方案 A 加密容器并发布 `v0.3.1`（架构门禁 `2026-12-21.5`）。

> 2026-12-21 · [第三批 XUE-15、26、28 验收](../../openspec/changes/archive/2026-12-21-unify-hub-indicators-replay/verification.md) · 单调度与股票池缓存、独立版本化情绪/滚动指标体系、复盘隔离及架构门禁 `2026-12-21.3` 已合入 `master` 并通过全量测试与真 Chrome CDP 验证。

> 2026-12-21 · [第二批 XUE-25、24、17 验收](../../openspec/changes/archive/2026-12-21-publish-snapshots-and-align-training/verification.md) · [使用与回退](../../openspec/changes/archive/2026-12-21-publish-snapshots-and-align-training/operations.md)。

> 2026-12-21 · [第一批实施与验证](../../openspec/changes/archive/2026-12-21-enforce-boundaries-audit-labels/verification.md) · [XUE-23 架构门禁](https://linear.app/xxxue/issue/XUE-23) · [XUE-24 隔离标签审计](https://linear.app/xxxue/issue/XUE-24)。

> 2026-12-21 · [架构阅读版 D1（待评审）](../../openspec/changes/define-stockadvisor-architecture/overview.html) · [现状审查](../../openspec/changes/define-stockadvisor-architecture/review.md) · [Linear 项目大纲 XUE-22](https://linear.app/xxxue/issue/XUE-22)。下方保留原阶段记录，实施与验收状态按关联任务核实。

> 2026-12-21 更新。以下 12 月 9 日的当日焦点池、150 只上限和采样周期已由[滚动监控设计](../../openspec/changes/rolling-focus/design.md)更新。全日覆盖及资源占用见[验收记录](../../openspec/changes/rolling-focus/verification.md)。

> 2026-11-08 首次建档；**2026-12-09 完成产品定位与架构重定稿**。
> 用法：按编号从小到大逐项推进；每项含【位置】【整改】【验收】。裁定不做的历史项标记 ❌ 并保留原因，不删条目。

2026-12-21 [历史数据与 Agent 边界](../../openspec/changes/archive/2026-12-21-build-market-history/design.md) · [接口核验与历史回放](../../openspec/changes/archive/2026-12-21-build-market-history/verification.md)

## 2026-12-09 产品定位与架构定稿

- **产品定位升级**：从单一“涨停板推荐工具”，升级为 **个人股票数据分析中台（内部自用）+ 全市场行情 / 情绪 / 题材板块监控系统（盘中准实时 + 盘后复盘）+ 选股推荐（收编为子模块）**。
- **部署与 C/S 形态**：
  - **远程 Server（国内 2核 2G 轻量云服务器 · 24h 常驻）**：**Go 实时采集与网关服务**（盘中多源并发采集 + 内存热态行情/大单/情绪聚合 + WebSocket/REST + Token 鉴权，常驻内存目标 `< 80MB`）+ **Python 盘后 ML/LLM Worker**（15:45 盘后触发，跑完即退出释放内存）。
  - **macOS 桌面客户端**：**Tauri v2 纯轻量客户端**（React + TS + Vite + ECharts，无 Python sidecar，安装包 `< 25MB`），通过 HTTPS/WSS 连接远程 Server；原网页端 `streamlit_app.py` 已退役。
- **三层监控数据策略（匹配 2C2G 物理边界）**：
  1. **L1 全市场宏观层（~5400 股 + 指数）**：每 5~15 秒拉 L1 快照（含五档）驻留内存，做相邻快照 Delta 差分捕捉瞬时大额成交、扫板、封单突变（主源：腾讯批量快照 / 通达信 TCP）。
  2. **L2 板块 / 题材 / 异动层**：行业 & 概念 1:N 板块涨幅与主力资金流、全市场盘中大单异动流、真实涨停/炸板/跌停池（东财控速 + 熔断退避）。
  3. **L3 涨停焦点全量数据层（核心）**：仅针对当日**涨停股 + 炸板股 + 连板/自选活跃池（~50–150 只）**，全天采集完整**分笔成交明细、大单监测、高频五档盘口变动与封单轨迹**，盘中实时推客户端、盘后全量归档。

## 顺序与依赖

```mermaid
graph LR
    S[10 安全 P0 与远程鉴权] --> H[15 Go 实时数据中台]
    H --> C[30 macOS Tauri 客户端]
    H --> M[20 选股推荐子模块<br/>Python Worker]
    C --> R[40 2C2G 云端部署与运维]
    M --> R
```

- **10 安全 P0 与远程鉴权**：`SEC-2`/`SEC-4`/`SEC-5` 已收口；`SEC-1` 换 Key 需用户操作；新增 `SEC-6`（远程 API Bearer Token 鉴权 + CORS 收口）作为上线前硬条件。
- **15 Go 实时数据中台**：新架构核心底座，含多源 Provider、三层监控、冷热分离存储、A 股交易日历与单调度中心、修复旧数据口径 4 大硬伤。
- **20 选股推荐子模块（Python Worker）**：保留既有 `app/` 的 ML + LLM + T+1 跟踪能力，按需触发跑完释放内存；继续补齐 `F-1 ~ F-9` 金融整改。
- **30 macOS Tauri 客户端**：原 PyInstaller sidecar 方案（`T-1 ~ T-8`）全部标记 ❌ 作废，改为纯轻量远程客户端（`C-1 ~ C-6`）。
- **40 2C2G 云端部署与运维**：聚焦国内 2C2G 云服务器 `systemd` 裸跑 + HTTPS/Tailscale + 备份巡检；公开发版/上架/公证项保持暂缓。

## 与 OpenSpec 的分工

本目录做**路线图总览**；每项变更的详细方案、流程图、任务与验收在 `openspec/changes/<name>/` 维护，完成后归档到 `openspec/specs/`。

| 路线图项 | OpenSpec change | 状态 |
|---|---|---|
| ~~P1 PyInstaller 打包可行性验证~~ | [add-packaging-spike](../../openspec/changes/archive/2026-12-21-add-packaging-spike/) | ❌ 已作废并归档（2026-12-09 改为远程 Server + 轻量客户端，不再打 sidecar） |
| Phase 1 Go 数据中台与盘后底座（HUB-1~4,6 + SEC-6） | add-go-data-hub | 待创建 |
| Phase 2 盘中三层实时监控与涨停全量盘口（HUB-5） | add-intraday-monitor | 待创建 |
| Phase 3 macOS Tauri v2 桌面客户端（C-1~6） | add-macos-client | 待创建 |
| Phase 4 推荐子模块金融整改（F-1/F-2/F-5/F-6） | fix-ml-finance | 待创建 |

## 状态约定

- `[ ]` 未开始 / `[~]` 部分完成 / `[x]` 已完成并验收 / ❌ 裁定不做（写原因）
- 标注 **owner:用户** 的项（如吊销 API Key、采购国内云主机）需你操作，其余由 AI 执行。

## 文件清单

| 文件 | 范围 | 条目 |
|---|---|---|
| [10-security-p0.md](10-security-p0.md) | 密钥治理 / 出库 / 历史清理 / 远程 API 鉴权 | SEC-1 ~ 6 |
| [15-data-hub-go.md](15-data-hub-go.md) | Go 实时采集网关 / 三层监控 / 冷热存储 / Worker 边界 | HUB-1 ~ 7 |
| [20-ml-finance.md](20-ml-finance.md) | 选股推荐子模块（Python Worker）金融缺陷整改 | F-1 ~ 9 |
| [30-tauri-client.md](30-tauri-client.md) | macOS Tauri v2 纯轻量桌面客户端（含废弃的 sidecar 记录） | C-1 ~ 6（原 T-1~8 ❌） |
| [40-release-growth.md](40-release-growth.md) | 2C2G 国内云部署 / 加密传输 / 备份巡检 | OPS-1 ~ 3（原 REL-1~6） |

## 证据锚点索引（关键 file:line）

- `.env` 历史密钥曾进入 `e402927 / d494e77 / 482806d` 三个提交（当前已 `git rm --cached` 出库，待 `SEC-1` 换 Key 与 `SEC-3` 清历史）
- `app/main.py:51-66,104-110` 内置调度器与根目录 `scheduler.py` 重复、无交易日历过滤；CORS `allow_origins=["*"]` 且 API 无鉴权
- `app/services/data_service.py:78-84` 炸板数把涨停池开板次数求和当市场炸板数（未拉炸板池 `stock_zt_pool_zbgc_em`）
- `app/external/akshare_client.py:154,210-216` 跌停家数按 `<= -9.9` 一刀切；`pre_close` 靠反推计算
- `app/repository/limit_up_repo.py:79` `sector` 仅存单一行业名，缺 1:N 题材概念映射
- `app/ml/trainer.py` 已补按交易日切分与 `P@3/P@5`，但 `X_val` 仍同时用于早停与评估
- `app/services/track_service.py` 已按板块分派涨停阈值，但收益仍按 T 日收盘价而非 T+1 开盘价
