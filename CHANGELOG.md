# Changelog

本文件按 [Semantic Versioning](https://semver.org/) 与 Git 附注标签（Annotated Tag）记录 StockAdvisor 的版本演进、对应 Linear 票据、架构防漂移门禁版本、重要契约变化与已知限制。

---

## [v0.5.0] - 2026-12-28

- macOS 增加集合竞价、龙虎榜与席位追踪，统一板块联动与资金流。支持股票右键、直接输入代码、工作台前进后退、图表放大和日夜主题。
- 焦点股增加历史涨停与炸板标签、盘口和分笔增量刷新、集合竞价分时展示。补充服务器历史行情及同花顺数据归档工具。
- 首次通过 GitHub Release 分发 Apple Silicon 桌面包。需要自行配置行情服务和令牌。服务端部署与历史回填独立执行。
- 回退时退出新版，恢复保留的旧客户端。旧源码标签为 `v0.4.1`，没有对应的历史 Release 安装包。

## [v0.4.1] - 2026-12-22

- 修复 WebSocket 广播与断开时的通道竞态，隔离焦点快照，限制采集任务重叠，保留混淆后的崩溃输出。Mac 由 LaunchAgent 管理隧道。
- 焦点列表和详情展示留池窗口内的累涨标签，支持筛选和查看到期日。阈值按服务端规则展示。
- [手动同步](deploy/README.md)四张本地结果表的展示列，云端只读显示历史推荐、模型排名、T+1 跟踪和回测。修复首次打开时股票池早于鉴权加载及 KPI 标题截断。
- [设计](openspec/changes/archive/2026-12-22-publish-hub-results/design.md) · [验收与数据差异](openspec/changes/archive/2026-12-22-publish-hub-results/verification.md)

## [v0.4.0] - 2026-12-21

**主题**：组合级双基准净值回测与 LLM 终审 vs 纯模型 Top-3 对照实验（[XUE-20](https://linear.app/xxxue/issue/XUE-20)）

### 新增与改进
- **Python 组合级双基准回测与 A/B 对照引擎（`F-6` / `F-7`）**
  - 新增 ORM 表 `model_ab_track_results` 与 `backtest_daily`（`app/models/orm.py`），由 `app/repository/backtest_repo.py` 独占写入权，与原有 `track_results` 历史证据物理隔离。
  - 新增 `app/services/backtest_service.py`（兼 CLI `python -m app.services.backtest_service`）与只读端点 `GET /api/backtest/summary`（`app/api/backtest.py`）：
    - 严格按交易日历精确下一交易日 `track_date == next_session(rec_date)` 计算 **T+1 开盘等权买入 → T+1 收盘卖出**净值、最大回撤、胜率与盈亏比，剔除 `is_buyable=0` 的一字涨停买不进标的，全不可买按空仓日（0.0% 收益、零扣费）记账，支持 `0bps`（无摩擦）与 `15bps`（双边 0.15%）双费率。
    - 同步计算**全买涨停池基准**（同口径 T+1 开盘可买等权）与**沪深 300 基准**（`app/external/akshare_client.py:fetch_index_daily`，新浪主源 + 腾讯/东财备源），缺失交易日保持 `null` 不造假。
    - 同步追踪同日「**纯模型 Top-3（可成交性硬过滤）**」与「**纯模型 Top-3（原始参考）**」，在严格对齐重叠交易日上输出 LLM 终审 vs 纯模型 Top-3 的累计收益差、日均收益差、胜率差、命中率差与最大回撤差，并接入 `TrackService.track_yesterday` 盘后增量刷新。
- **Go 只读网关与 TrackSummary 兼容升级（`server-go/`）**
  - 新增 `internal/model/backtest.go`、`internal/store/backtest.go` 与鉴权只读端点 `GET /api/v1/backtest/summary`（支持任意 `cost_bps` 确定性派生，未建表优雅返回空 200）。
  - 兼容补齐 `TrackResultItem` / `TrackSummary` 的 `low_price`、`open_max_return`、`open_close_return`、`is_buyable`、`buyability_reason` 等可选字段读取。
- **macOS 客户端 `⌘5 AI 选股推荐` 工作台升级（`client-macos/`）**
  - 升级 [Recommender/index.tsx](client-macos/src/pages/Recommender/index.tsx) 为 **4 曲线同图对照（LLM 精选 / 纯模型 Top-3（可买过滤）/ 全买涨停池基准 / 沪深 300 基准**，图例可展开原始 Top-3），新增 `0% / 0.15%` 费率切换（`reqSeq` + `AbortController` 防竞态）、KPI/A/B 对比条及 `T+1 跟踪明细` 开盘可买收益列。

### 缺陷修复
- **修复 Go `modernc.org/sqlite` 扫描 SQLAlchemy `DATE` 列失配**：`server-go/internal/store/{sqlite.go,backtest.go}` 统一使用 `CAST(... AS TEXT)` + `normalizeDateOnly` 截断 `YYYY-MM-DD`，彻底消除跨端扫描 `DATE` 列为 RFC3339 导致日历对齐丢失的问题。

### 架构与验收
- 架构防漂移门禁升级至 **`2026-12-21.6`**（`violation=0, governance=0, unable=0, info=0, debt=16, runtime.ok=True`）。
- Python `pytest` **238 passed**；Go 全 10 包 `-race` + `go vet` 全绿；客户端 `tsc` + `vite build` + 真 Chrome CDP **8/8** 场景全绿；临时副本真实历史 20 日回测 Python vs Go **100% 逐项一致**；OpenSpec 验收记录：[openspec/changes/archive/2026-12-21-add-portfolio-backtest-and-ab-eval/verification.md](openspec/changes/archive/2026-12-21-add-portfolio-backtest-and-ab-eval/verification.md)。

---

## [v0.3.1] - 2026-12-21

**主题**：标准分时图、320 日前复权日 K 线、重点池一年日线自动补齐与客户端看盘体验打磨

### 新增与改进
- **标准当日分时图与 320 日前复权日 K 线后端（Go `server-go/`）**
  - 新增契约模型 `internal/model/kline.go` 与独立冷库表 `hub_kline_daily`（`internal/store/kline.go`，与未复权 `hub_daily_bars` 物理隔离，绝不污染 `focus.rolling.v1` 滚动规则）。
  - 腾讯主源（`web.ifzq.gtimg.cn` 分时与 `qfq` 前复权日 K）+ 通达信 TCP 备源（`0x0537` 分时 / `0x052D` 日 K）统一接入 `FailoverQuoteProvider`，遵循 `HUB_TDX_MODE` 自动故障转移。
  - 新增只读端点 `GET /api/v1/market/minute/{code}` 与 `GET /api/v1/market/kline/{code}`（默认 `days=320`、上限 `640`、默认 `adjust=qfq`），历史复盘与 `readonly=true` 严格只读冷库、按 `<= date` 截断且零外网/零写库副作用。
- **重点监控池 1 年日 K 线自动补齐**
  - `Collector.BackfillFocusKlines(ctx, 320)` 自动扫描滚动重点池全部成员（涨停、炸板、自选及累计涨幅达标股），仅对冷库不足 `240` 根或落后最新交易日的标的温和节流补齐 320 个交易日前复权日 K 线，接入启动热身与盘后归档流程。
- **macOS 客户端涨停焦点三态图表切换（`client-macos/`）**
  - `FocusMonitor` 中心主图新增 **`分时`（默认）| `日K` | `封单轨迹`** 三切换，并严格纳入 `reqSeq` + `AbortController` + `(code, date, mode)` 防竞态校验：
    - `分时`：标准 A 股分时（价格线 + 黄色 VWAP 均价线 + 昨收基准虚线 + 底部分钟红绿量柱，固定 09:30–11:30 / 13:00–15:00 241 分钟坐标轴）。
    - `日K`：前复权红涨绿跌蜡烛图 + `MA5 / MA10 / MA20 / MA60` + 成交量副图 + 鼠标滚轮与滑块缩放（默认视野展示最近 90 天，可拉远查看全部 320 天；复盘模式按 `<= 复盘日期` 严格截断）。
    - `封单轨迹`：保留原有双轴买一封单金额与分时涨幅曲线。

### 缺陷修复
- **盘后封单轨迹防脏点**：`HotStore.UpdateFocusStockData` 优先使用 `quote_time` 作为封单时间点，在 `phase == "closed"` 且已有收盘点后强刷不再追加 `21:18` 等盘后时钟时间点。
- **东财异动雷达可读格式化**：修复 `EastMoneyProvider.FetchIntradayAlerts` 对 3 字段异动（如 `8201` 火箭发射、`8202` 快速反弹等）的涨跌幅解析与中文明细格式化，同时在客户端 `AlertsRail` 增加兜底格式化 `formatAlertDetail`。
- **涨停焦点底栏防裁切**：修正 `client-macos/src/styles/app.css` 中 `.focus-layout` 与图表容器弹性约束，真 Chrome CDP 验证 `1280×800` / `1440×900` / `1440×1000` 下底部 `.focus-metrics-bar` 均完整可见。

### 架构与验收
- 架构防漂移门禁升级至 **`2026-12-21.5`**（新增 4 组 Go/TS 分时与日 K 契约，`violation=0, governance=0, unable=0, info=0, debt=16, runtime.ok=True`）。
- Go 全 10 包 `-race` + `go vet` 通过；Python 235 passed；客户端 `tsc` + `vite build` + 真 Chrome CDP **7/7** 场景全绿；OpenSpec 验收记录：[openspec/changes/archive/2026-12-21-add-kline-minute-and-ui-polish/verification.md](openspec/changes/archive/2026-12-21-add-kline-minute-and-ui-polish/verification.md)。

---

## [v0.3.0] - 2026-12-21

**主题**：数据源抗断连（TDX TCP 备源）、千股监控池容量核验与量化实盘口径收口（Batch 4）

### 新增与改进
- **通达信 TCP 二进制备源与自动 Failover（[XUE-16](https://linear.app/xxxue/issue/XUE-16)）**
  - 新增纯 Go 协议编解码与适配器 `server-go/internal/provider/{tdx_codec.go,tdx.go,failover.go}`，支持现代单帧握手（`0x000d` / `Control=0x01`）、zlib 解压、五档盘口（`0x053e`）、大盘指数与分页分笔成交（`0x0fc5`），惰性建连不阻塞启动。
  - 支持 `SelectFastestHost` 并行测速择优与断线自动切节点；`FailoverQuoteProvider` / `FailoverHubProvider` 支持 `HUB_TDX_MODE=off|auto|tdx_only`（默认 `auto`），主源失败或熔断时自动无感切 TDX；新增 `-tdx-smoke` 实盘探针。
  - `HotStore` 在备源行情缺股票名称/流通市值/涨跌停价时自动保留已有元数据，防止切换时画面字段闪烁。
- **千股监控池容量压测与覆盖率遥测（[XUE-27](https://linear.app/xxxue/issue/XUE-27)）**
  - 新增 `server-go/internal/model/capacity.go`、`server-go/internal/store/capacity.go` 与零副作用只读接口 `GET /api/v1/system/coverage`，严格区分轮询成功率、五档在池分母覆盖率（99% 目标标明 `provisional`）与无独立真值分笔状态（`unverified_no_ground_truth`）。
  - 泛化 `Collector.ProviderHealths()`，自动汇聚主备源 `DetailHealths()`。
  - 新增离线压测 CLI `server-go/cmd/capbench`，实测 **1,000 / 1,700 / 4,600** 三档合成规模（峰值堆内存 `10.72 MB`、盘后归档 `479 ms`、SQLite `12.5 MB`）。
- **T+1 开盘买入可实现收益与统一涨停阈值（[XUE-18](https://linear.app/xxxue/issue/XUE-18)）**
  - 将板块涨停阈值表抽离至 `app/config.py:LIMIT_UP_THRESHOLDS`（支持环境变量覆盖）。
  - `track_results` 及追踪 API 新增 `low_price`、`open_max_return`、`open_close_return`、`is_buyable`、`buyability_reason` 与 `buyable_count` / `unbuyable_count` / `avg_open_*_return`，准确识别 T+1 一字涨停不可买并从可实现均收益中剔除，保留既有 `max_return`/`close_return`/`is_hit` 口径不变。
  - `app/models/database.py:init_db` 新增通用幂等列迁移 `_ensure_sqlite_columns`，存量 SQLite 库无损升级。
- **候选池可成交性硬过滤与无泄漏概率重校准（[XUE-19](https://linear.app/xxxue/issue/XUE-19)）**
  - 新增 `app/services/tradability_filter.py`，送入 LLM 前硬剔除全天一字板及高封单/流通比标的，保留换手板并分级标注（`高/中/低`），在 `LLMService.recommend` 中增加防幻觉门卫拦截被剔除代码。
  - 新增 `app/ml/calibrator.py`（Platt / Isotonic 校准与 Brier / ECE / 校准斜率评估），训练保留 `scale_pos_weight`，校准器严格仅在 `early_stop` 段拟合（零 holdout 泄漏），随 `save_model` 写入向后兼容 sidecar `calibrator_YYYYMMDD.pkl`；预测与 API 明确区分 `limit_up_prob`（校准概率）、`raw_score` 与 `calibration_method`。

### 缺陷修复
- **修复容器 UTC 时区导致封单轨迹/异动时间慢 8 小时**：[hot.go](server-go/internal/store/hot.go) 统一使用 `calendar.ShanghaiLoc` 格式化 `15:04:05`，并在 [deploy/docker-compose.yml](deploy/docker-compose.yml) 显式设置 `TZ=Asia/Shanghai`。

### 架构与验收
- 架构防漂移门禁升级至 **`2026-12-21.4`**（`violation=0, governance=0, unable=0, info=0, debt=16, runtime.ok=True`）。
- Python `pytest` **235 passed**；Go 全 10 包 `go test -race ./...` + `go vet ./...` 全绿；实盘 `-tdx-smoke` 实测联通（39ms 择优，19ms 拉回真实五档与 200 条分笔）。
- OpenSpec 验收记录：[openspec/changes/archive/2026-12-21-stabilize-hub-and-quant-filters/verification.md](openspec/changes/archive/2026-12-21-stabilize-hub-and-quant-filters/verification.md)。

### 已知限制
- `XUE-27` 已完成离线三档压测与线上覆盖率遥测接入，仍需在 `voice-screen` 连续实盘运行 3 个完整交易日完成实盘覆盖率验收。
- `⌘5 AI 选股推荐` 页在方案 A 下等待本地 Mac 跑完 `run_pipeline.py --from-hub` 后的纯结果表回传闭环。

---

## [v0.2.0] - 2026-12-21

**主题**：数据底座分层重构、架构防漂移门禁、macOS 桌面客户端与方案 A 加密部署（Batch 1–3，基线提交 `8ef8985`）

### 新增与改进
- **架构防漂移门禁与标签审计（Batch 1 · XUE-23 / XUE-24）**
  - 建立 G1–G6 自动化架构检查器（`tools/architecture/check.py`），覆盖 Go / Python / TypeScript 依赖方向、数据表与文件写入权、契约快照、时序规则与运行时 SQLite 权限探针。
  - 完成 3,191 条样本 T+1 标签只读审计与逐股核对页面。
- **版本化快照发布、日历对齐与三段式时序训练（Batch 2 · XUE-25 / XUE-24 / XUE-17）**
  - 实现快照质量判定（区分 `complete`/`partial`/`failed` 与合法空池、资金流 `NULL` 与真实 `0`）、版本发布与显式回退。
  - 接入交易所日历 `market_calendar.py`、候选标签版本切换及 70/10/20 三段式跨段清洗训练，严格禁止预测加载未来模型。
- **单调度收口、独立纯指标与复盘彻底隔离（Batch 3 · XUE-15 / XUE-26 / XUE-28）**
  - `hub_stock_universe` 持久化全市场 5,587 只股票代码表，容器重启 36ms 秒级恢复；Python `--from-hub` 零 AKShare 复用中台数据；关闭 FastAPI 内置调度并废弃旧 `scheduler.py`。
  - 抽离纯计算指标层 Go `internal/indicators` 与 Python `app/indicators`（`market.sentiment.v2` 默认区分 `null` 与真实 `0.0/冰点`，`focus.rolling.v1` 跨端可配置统一，永久清零 `store -> provider` 旧债）。
  - 前后端严格隔离实时与历史复盘状态（`reqSeq` + `AbortController` + 只读零副作用），通过真 Chrome CDP 6/6 场景 E2E。
- **macOS Tauri v2 桌面客户端与方案 A 加密部署**
  - `client-macos/` 五大工作台上线，Bearer Token 托管至 macOS Keychain。
  - 完成 `voice-screen`（4C8G Rocky Linux 10）方案 A 加密部署：`garble` 混淆无 Shell `FROM scratch` 镜像、12GB LUKS2 加密卷、fail-closed 配置、轮转 JSON 日志、盘后 WAL 热备与 SSH 隧道运维脚本 `deploy/`。

### 架构与验收
- 架构防漂移门禁版本：**`2026-12-21.3`**（`violation=0, debt=16`）；Python 211 passed；Go 全包 `-race` 通过。

---

## [v0.1.0] - 2026-12-09

**主题**：早期原型基线
- Python 盘后涨停板 LightGBM + DeepSeek 8 步推荐流水线与基础 Go 数据中台原型。
