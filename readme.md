# StockAdvisor · 个人股票数据中台、实时看盘与量化研究平台

[下载最新正式版](https://github.com/xxy757/RecommenderSystem/releases/latest) · [更新记录](CHANGELOG.md) · [开发与发布约定](AGENTS.md)

> **纯监控、研究与辅助分析系统 —— 绝不自动下单。**

StockAdvisor 已从早期的单一 Python 盘后涨停推荐工具，演进为**数据层与代码层严格分层解耦**的个人股票数据中台与智能研究平台：

- **基础数据与实时采集底座（Go `server-go/`）**：全市场 A 股清单（同花顺官方 API + `hub_stock_universe` 持久化缓存）、L1 全市场实时快照（腾讯）、L2 板块/资金流/四池/异动（东财）、L3 滚动 10 日强势股焦点池分笔与封单轨迹；内置版本化快照发布、质量判定与单调度引擎。
- **独立纯计算指标层（Go `internal/indicators/` + Python `app/indicators/`）**：版本化综合情绪指标（`market.sentiment.v2` 默认区分缺失 `null` 与真实零分 `0.0/冰点`，与 `v1` 共存可回退）与跨端统一可配置滚动规则（`focus.rolling.v1`），共享跨语言黄金测试集。
- **轻量桌面看盘客户端（macOS `client-macos/`）**：Tauri v2 + React 19 + TypeScript + ECharts，七大工作台（总览 / 竞价 / 情绪 / 板块 / 焦点 / 龙虎 / 荐股），实时与历史复盘状态彻底隔离（`reqSeq` + `AbortController` + 零只读副作用）。
- **本地量化研究与 ML/LLM 流水线（Python `app/`）**：真实交易日历 T+1 标签与跟踪、`--from-hub` 零 AKShare 复用中台数据、70/10/20 三段式时间隔离 LightGBM 训练与截止日模型选择、DeepSeek 终审推荐；基础行情从服务器获取，研究和模型计算留在本机。
- **架构防漂移门禁（`tools/architecture/`）**：自动化检查 Go / Python / TypeScript 跨层依赖、数据写入归属、公开契约与公式快照、时序一致性及运行时 SQLite 写权限隔离。

---

## 一、整体架构与方案 A 加密部署拓扑

服务器加密卷统一保存基础数据。Go 容器维护实时 SQLite，宿主机按需采集同花顺历史数据到 DuckDB。Mac 保留策略、模型和研究副本。见[历史库操作](deploy/README.md#服务器历史基础库)。

```mermaid
flowchart LR
    subgraph EXT["上游行情源"]
        HT[同花顺官方 API<br/>全市场清单 / 历史日线]
        TX[腾讯行情<br/>L1 全市场快照]
        EM[东方财富<br/>四池 / 板块 / 分笔]
    end

    subgraph VPS["云服务器 voice-screen (4C8G · Rocky Linux 10)"]
        GO["Docker: svc-hub (FROM scratch)<br/>garble 混淆 Go 静态二进制<br/>仅绑 127.0.0.1:18080 · 无日志 stdout"]
        LUKS[("LUKS2 加密卷 /mnt/svc-vault<br/>db/state.db (SQLite WAL)<br/>backups/state-YYYY-MM-DD.db<br/>logs/hub.log (轮转 JSON)<br/>config/runtime.cfg")]
        HIST[历史采集] -->|日线、三池、天梯| HDB[(加密卷 market.duckdb)]
        GO <--> LUKS
    end

    subgraph MAC["本地 macOS（策略核心 & 看盘端）"]
        TUN["SSH 加密隧道<br/>./deploy/tunnel-mac.sh<br/>127.0.0.1:8080 → 18080"]
        APP["Tauri v2 桌面客户端<br/>client-macos (Bearer Token 存 Keychain)"]
        SYNC["数据与日志拉取<br/>./deploy/sync-to-mac.sh"]
        PY["Python ML/LLM & 历史研究<br/>run_pipeline.py --from-hub<br/>DuckDB / Parquet / LightGBM"]
        APP -->|HTTP/WS| TUN
        SYNC -->|SSH| LUKS
        SYNC --> PY
    end

    HT -->|历史 API| HIST
    HT & TX & EM --> GO
    TUN <-->|SSH 加密转发| GO
```

详细架构图与治理边界见 [docs/architecture.md](docs/architecture.md) 与 [架构阅读版 D1](openspec/changes/define-stockadvisor-architecture/overview.html)。

---

## 二、快速上手：用 macOS 客户端连接真实服务器后端

服务器 `svc-hub` 已在 `voice-screen` 上运行并实时采集全市场数据，本机桌面客户端按以下 3 步即可直接连接真实后端：

```bash
# 1. 打开加密 SSH 隧道（保持该终端运行，将远程 127.0.0.1:18080 映射到本机 8080）
./deploy/tunnel-mac.sh

# 2. 在另一个终端启动 macOS Tauri 桌面客户端（或直接打开打包好的 StockAdvisor.app）
cd client-macos
npm run tauri dev
```

3. 在客户端中按 `⌘,` 进入 **设置**：
   - 环境选择 **`本地调试`（`http://127.0.0.1:8080`）**；
   - 查看本机独占凭据文件 `~/.config/stockadvisor/voice-screen.env` 中的 `HUB_API_TOKEN` 值，填入 Token 栏并保存（存入 macOS Keychain，不落明文）；
   - 点击连接测试通过后即可在五大工作台查看真实全市场行情、情绪 v2 曲线、题材板块与涨停焦点盘口。

---

## 三、日常运维与本地研究命令

### 1. 远程加密服务运维（在 Mac 本机执行，详见 [deploy/README.md](deploy/README.md)）

```bash
./deploy/vault.sh status          # 检查 LUKS 挂载、容器内存/状态、零泄漏校验与 /health
./deploy/vault.sh logs 100        # 查看加密卷内最新 100 条结构化 JSON 运行日志
./deploy/sync-to-mac.sh           # 拉取当日一致性 SQLite 热备与日志到本地 data/remote-sync/
./deploy/build-and-deploy.sh      # 本地 garble 混淆交叉编译并更新远程 FROM scratch 镜像
./deploy/vault.sh unlock          # 服务器重启后远程解锁 LUKS2 加密卷并启动容器
./deploy/vault.sh lock            # 优雅停服（WAL checkpoint）并锁定卸载加密卷
```

> **重要**：LUKS2 解锁口令与 `HUB_API_TOKEN` 仅保存在你本机的 `~/.config/stockadvisor/voice-screen.env`（`chmod 600`，未入库、未明文存放在服务器）。请务必妥善备份该文件至个人密码管理器。

### 2. 本地盘后选股流水线（复用服务器同步回来的中台数据）

```bash
# 先同步服务器当日一致性 SQLite 备份到本地 data/remote-sync/backups/
./deploy/sync-to-mac.sh

# 指定同步回来的数据库，零 AKShare 重复抓数运行完整盘后流水线
SQLITE_PATH=data/remote-sync/backups/state-YYYY-MM-DD.db \
  .venv/bin/python run_pipeline.py --date YYYY-MM-DD --from-hub
```

### 3. 本地开发测试与架构门禁

```bash
# 架构防漂移门禁（含静态分析 + 运行时 SQLite 权限隔离探针）
.venv/bin/python tools/architecture/check.py --json

# Python 全量单元测试与集成测试
.venv/bin/python -m pytest tests -q

# Go 全包竞态检查与静态校验
(cd server-go && go test -race ./... && go vet ./...)

# macOS 客户端类型检查、生产构建与真 Chrome CDP 复盘隔离 E2E
(cd client-macos && npm run build && node scripts/verify_replay_isolation.mjs)
```

---

## 四、项目目录结构

```text
RecommenderSystem/
├── server-go/                   # Go 实时数据中台（采集、单调度、REST/WS、SQLite、快照发布）
│   ├── cmd/server/              # 服务入口（支持 -config-file fail-closed 与轮转 JSON 日志）
│   └── internal/
│       ├── api/                 # REST + WebSocket 网关、Token 鉴权、只读/复盘零副作用隔离
│       ├── calendar/            # 沪深北交易日历与交易时段判定
│       ├── config/              # 环境变量与加密卷配置文件加载
│       ├── engine/              # L1/L2/L3 采集编排与盘后归档
│       ├── indicators/          # 纯计算指标层（market.sentiment.v1/v2、focus.rolling.v1）
│       ├── model/               # 公共值类型、涨跌停规则、复盘响应契约
│       ├── provider/            # 同花顺 / 腾讯 / 东财行情适配器
│       ├── scheduler/           # 唯一交易日历驱动调度器 + 盘后 WAL 热备
│       ├── store/               # HotStore 内存热态、ColdStore SQLite、快照/指标/复盘仓储
│       └── worker/              # 盘后一次性 Python Worker 触发器（方案 A 默认关闭）
├── client-macos/                # Tauri v2 + React + TS + ECharts macOS 看盘客户端
│   ├── src/                     # 五大工作台、HubContext（实时/复盘状态槽隔离）、Keychain 适配
│   └── scripts/                 # 真 Chrome CDP 复盘隔离自动化校验脚本
├── app/                         # Python 量化研究、盘后 ML/LLM 流水线与历史工具
│   ├── indicators/              # 纯计算 Python 指标层（与 Go 共享黄金测试集）
│   ├── ml/                      # 特征工程、70/10/20 三段式 LightGBM 训练、截止日预测
│   ├── repository/              # SQLAlchemy ORM 仓储 + hub_source.py（--from-hub 只读复用）
│   ├── services/                # 8 步流水线服务编排（步骤隔离 + 业务状态细分）
│   └── utils/                   # 纯日历 market_calendar.py、日志与日期工具
├── deploy/                      # 方案 A 加密 Docker/LUKS 部署脚本、Dockerfile 与运维文档
├── tools/
│   ├── architecture/            # 架构防漂移门禁（G1–G6、契约快照 2026-12-21.5、运行时探针）
│   └── label_audit/             # T+1 训练标签只读审计与逐股核对页面生成器
├── openspec/                    # 正式规格（specs/）、进行中变更（changes/）与归档验收（changes/archive/）
├── docs/                        # 架构总览、整改路线图（docs/TODO/00-README.md）与原型
└── tests/                       # 235+ 项 Python 测试与跨语言指标黄金样本
```

---

## 五、关键文档索引

- 版本发布记录：[CHANGELOG.md](CHANGELOG.md)
- 整体架构设计与审查：[docs/architecture.md](docs/architecture.md) · [D1 架构阅读版](openspec/changes/define-stockadvisor-architecture/overview.html)
- 整改与迭代总览：[docs/TODO/00-README.md](docs/TODO/00-README.md) · [Linear 项目大纲 XUE-22](https://linear.app/xxxue/issue/XUE-22)
- 方案 A 加密容器运维手册：[deploy/README.md](deploy/README.md)
- 客户端使用与构建：[client-macos/README.md](client-macos/README.md)
- 各批次验收证据（已归档）：
  - 第一批（XUE-23/24 架构门禁与标签审计）：[verification.md](openspec/changes/archive/2026-12-21-enforce-boundaries-audit-labels/verification.md)
  - 第二批（XUE-25/24/17 快照发布与时序训练）：[verification.md](openspec/changes/archive/2026-12-21-publish-snapshots-and-align-training/verification.md)
  - 第三批（XUE-15/26/28 单调度、独立指标与复盘隔离）：[verification.md](openspec/changes/archive/2026-12-21-unify-hub-indicators-replay/verification.md)
  - 第四批（XUE-16/27/18/19 TDX 备源、千股压测与量化实盘口径）：[verification.md](openspec/changes/archive/2026-12-21-stabilize-hub-and-quant-filters/verification.md)
  - `v0.3.1`（标准分时图、320 日 K 线、重点池补齐与 UI 打磨）：[verification.md](openspec/changes/archive/2026-12-21-add-kline-minute-and-ui-polish/verification.md)
