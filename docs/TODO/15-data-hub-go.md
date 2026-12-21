# 15 · Go 实时数据中台与三层监控引擎（核心底座）

> 2026-12-21 更新。以下 12 月 9 日的当日焦点池、150 只上限和采样周期已由[滚动监控设计](../../openspec/changes/rolling-focus/design.md)更新。全日覆盖及资源占用见[验收记录](../../openspec/changes/rolling-focus/verification.md)。

> 定稿依据：2026-12-09 架构拍板 —— **国内 2核 2G 轻量云服务器**常驻 Go 服务（目标常驻内存 `< 80MB`），内部数据中台统一采集、清洗、冷热存储与推送；Python 仅作为盘后按需触发的 ML/LLM Worker（跑完即退出）。

---

## [x] HUB-1 Go 服务端骨架与网关基建

- 【位置】新建 `server-go/`（独立 `go.mod`）
- 【整改】
  1. 搭建轻量 HTTP REST + WebSocket/SSE 网关（标准库 `net/http` 或 `chi`/`gin` + `gorilla/websocket`）
  2. 统一 Bearer Token 鉴权中间件（对接 `SEC-6`）、结构化日志、优雅退出（SIGTERM）
  3. 提供 `/health`（进程内存/goroutine/各数据源健康灯：正常/延迟/降级）
- 【验收】编译单二进制启动后 RSS 内存 `< 30MB`；`/health` 返回 200，业务接口无 Token 返回 401

## [x] HUB-2 A 股交易日历与单调度中心

- 【位置】`server-go/internal/scheduler/`；同时停用 `scheduler.py` 与 `app/main.py:51-66` 的重复内置调度
- 【整改】
  1. 维护 A 股真实交易日历（剔除周末及法定节假日，支持年度自动同步/手工覆盖）
  2. 严格时段门控：
     - **盘前准备**（09:10–09:15）：初始化当日内存态、刷新交易日与前日涨停池
     - **盘中交易时段**（09:15–11:35、12:55–15:05）：运行三层准实时采集
     - **盘后归档时段**（15:15–15:45）：日终全量归档 → 触发 Python ML/LLM Worker
     - **非交易时段/节假日**：采集完全休眠，仅响应客户端历史查询
- 【验收】单测覆盖工作日/周末/节假日/午休边界切换；全系统只保留 Go 唯一调度源

## [~] HUB-3 可插拔多数据源 Provider 抽象（防国内云 IP 封控）

- 【位置】`server-go/internal/provider/`
- 【问题】国内云服务器公网 IP 高频访问东财网页接口极易触发限流断连；原有 `akshare_client.py` 单源同步阻塞且 `time.sleep(5)`
- 【整改】定义统一 `MarketProvider` 接口，实现多源互补：
  - **实时行情主源**：腾讯批量快照（`qt.gtimg.cn`）+ **通达信 TCP 二进制协议（TDX）** —— 负责全市场 L1 快照、指数、重点池五档与分笔成交，对国内云 IP 极稳
  - **特色情绪/题材源**：东方财富 Push2 接口（Go 控速 + 连接池 + 指数退避 + 熔断降级）—— 负责涨停池、**炸板股池**、跌停池、昨涨停表现、行业/概念板块资金流、全市场盘中异动流
  - 预留 `Provider` 插件位，未来接入券商 miniQMT 或付费 L2 无需改动上层存储与客户端
- 【验收】模拟单一源超时/限流时自动降级并在 `/health` 标红，不阻塞其他采集协程

## [x] HUB-4 L1 全市场宏观层 & L2 板块/情绪/异动层（并修复旧口径 4 大硬伤）

- 【位置】`server-go/internal/collector/` + `server-go/internal/engine/`
- 【整改】
  1. **L1 全市场宏观层（每 5~15 秒）**：拉取全 A 股 ~5400 只 L1 快照（含五档）与主要指数，仅驻留内存；通过**相邻快照 Delta 差分**捕捉瞬时大额成交、扫板、封单突变
  2. **修复旧数据口径 4 大硬伤**：
     - 炸板数改从**真实炸板池**（`stock_zt_pool_zbgc_em`）统计，不再把涨停池开板次数求和（修复 `data_service.py:78-84`）
     - 涨跌停家数按板块精确分派阈值（主板 10% / 创业科创 20% / 北交 30% / ST 5%，修复 `akshare_client.py:154`）
     - `pre_close` 直接取行情源字段，不再用涨跌幅反推（修复 `akshare_client.py:210-216`）
     - 板块拆分为**行业 + 概念/题材 1:N 多对多映射**（修复 `limit_up_repo.py:79` 单字段局限）
  3. **L2 情绪与题材层（每 15~60 秒）**：
     - 情绪指标：涨跌分布、成交额、真实涨停/跌停/炸板数、炸板率、最高连板与连板晋级率、**昨涨停今日溢价率**、综合情绪指数
     - 题材板块：行业/概念涨幅榜、主力资金（超大单/大单/中单/小单）净流入、板块内涨停家数与前排龙头
     - 盘中异动流：接入东财大笔买入/大笔卖出/火箭发射/封涨停/打开涨停/高台跳水事件流
- 【验收】盘中实测全市场一轮刷新耗时 `< 3s`；情绪/板块口径与主流看盘软件误差在可解释范围内

## [x] HUB-5 L3 涨停焦点全量数据层（核心差异化能力）

- 【位置】`server-go/internal/focus/`
- 【范围约束】**只抓焦点池全量明细，绝不扫全市场 5400 股逐笔**（完美匹配 2C2G 带宽与磁盘）：
  - 焦点池动态成员（约 50~150 只/日）：当日已涨停股 + 曾触及涨停/炸板股 + 连板梯队 + 用户自选关注池
- 【整改】
  1. **盘中实时（每 3 秒）**：为焦点池采集详细**分笔成交明细**（按金额阈值标记大单/超大单、主动买卖方向）+ **高频五档盘口变动轨迹**（买一封单金额/手数变化曲线、撤单/压单异动）
  2. **客户端点击下钻**：用户在 macOS 客户端点开任意一只股票时，按需拉取该股当日完整分时 + 分笔大单 + 五档
  3. **盘后归档**：收盘后将当日涨停/炸板焦点池的完整分笔与盘口轨迹压缩归档，既支持复盘回放，也为后续 ML 特征（封单稳定度、回封大单强度等）提供高价值底座
- 【验收】150 只焦点股盘中运行 4 小时，Go 内存峰值 `< 100MB`，单日归档体积 `< 20MB`

## [x] HUB-6 冷热分离存储与查询/推送 API

- 【位置】`server-go/internal/storage/`、`server-go/internal/api/`
- 【整改】
  1. **热层（内存）**：最新一帧全市场 5400 股快照 + 当日每分钟情绪/板块 RingBuffer + 焦点池盘口/大单事件队列
  2. **冷层（SQLite WAL，与旧库兼容演进）**：
     - 保留既有 6 张表供推荐子模块兼容
     - 新增日频归档表：`market_indices_daily`、`market_breadth_daily`（增强情绪）、`intraday_sentiment_1m`（分钟级情绪曲线）、`sector_daily`、`stock_sector_map`（1:N）、`limit_broken_pool`（炸板池）、`limit_down_pool`（跌停池）、`prev_limit_up_perf`（昨涨停表现）、`focus_tick_archive`（焦点股分笔/大单归档）
  3. **统一对外接口**：
     - REST：`/api/v1/market/*`、`/api/v1/sentiment/*`、`/api/v1/sectors/*`、`/api/v1/focus/*`、`/api/v1/recommendations/*`、`/api/v1/tracking/*`
     - WebSocket：`/ws/v1/stream`（支持订阅频道：`market_overview`、`sentiment`、`sectors`、`alerts`、`focus:<stock_code>`）
- 【验收】2C2G 环境压测并发读写无 `SQLITE_BUSY`；客户端断线重连后可无缝补齐当日曲线

## [x] HUB-7 Python 盘后 ML/LLM Worker 协作边界

- 【位置】`server-go/internal/worker/` + `run_pipeline.py`
- 【整改】
  1. 15:45 盘后归档完成后，由 Go 调度器以独立子进程拉起 Python Worker（如 `python run_pipeline.py --date YYYY-MM-DD --from-hub`），复用 Go 已落库的准确数据执行特征工程 → 训练 → 预测 → DeepSeek 推荐 → T+1 跟踪
  2. Python 进程跑完即退出，**盘中 0MB Python 内存占用**；执行状态与步骤日志回写数据库并通过 Go 推给客户端
- 【验收】盘中 `ps` 无常驻 Python 进程；盘后自动触发一次完整推荐流程，峰值结束后内存回落至 `< 80MB`
