# 30 · macOS Tauri v2 桌面客户端（纯轻量 C/S 架构）

> **2026-12-09 重大裁定变更**：
> 架构从「本机 PyInstaller Sidecar 打包」切换为 **「国内 2C2G 远程 Server（Go + Python Worker）+ macOS Tauri v2 纯轻量桌面客户端」**。
> 原 `T-1 ~ T-8` 中的 PyInstaller sidecar、数据目录迁移、sidecar 进程管理、客户端存 DeepSeek Key 全部标记 ❌ 作废，不再执行；客户端聚焦消费远程 Go 网关的 REST + WebSocket 数据流，安装包体积压在 `< 25MB`。
> 原网页端 `streamlit_app.py` 已在 Phase 0 正式退役。

---

## 新路线任务（C-1 ~ C-6）

### [ ] C-1 Tauri v2 轻量工程骨架（macOS arm64）

- 【位置】新建 `client-macos/`（Tauri v2 + React + TypeScript + Vite + ECharts）
- 【整改】搭建无 sidecar 的纯桌面工程；窗口默认最小尺寸 `1280×800`，支持深/浅色专业看盘主题、左侧固定工作台导航、顶部实时行情/连接状态栏
- 【验收】`cargo tauri build` 成功产出 macOS arm64 `.app`；产物 `< 25MB`；冷启动 `< 1.5s`

### [ ] C-2 远程服务端连接、鉴权与实时流基建

- 【位置】`client-macos/src/services/` + Tauri Rust Keychain 插件
- 【整改】
  1. 设置页配置远程 Server 地址（支持“本地调试 / 远程 2C2G 正式”一键切换）与 Bearer Token（Token 存 macOS Keychain，不落明文配置）
  2. 封装统一 HTTP Client + WebSocket 实时订阅管理器（自动心跳、断线指数退避重连、重连后增量补齐当日曲线）
  3. 顶栏展示各数据源健康灯（来自 `/health`：腾讯/TDX/东财状态与数据延迟秒数）
- 【验收】无 Token 提示配置；服务端重启后客户端 5 秒内无感重连并恢复实时刷新

### [ ] C-3 工作台 1：全市场行情监控

- 【位置】`client-macos/src/pages/MarketOverview/`
- 【整改】展示主要指数、全市场涨跌分布直方图、两市成交额与较昨日增减、真实涨停/跌停/炸板家数与炸板率、连板梯队全景视图（支持盘中准实时刷新与盘后历史日期回看）
- 【验收】盘中刷新无卡顿、无 console error；涨跌颜色符合 A 股红涨绿跌习惯，图例支持开关切换

### [ ] C-4 工作台 2：市场情绪监控

- 【位置】`client-macos/src/pages/Sentiment/`
- 【整改】
  1. **盘中分时情绪曲线**：当日涨停数、炸板率、上涨家数、综合情绪指数的分钟级叠加走势
  2. **多日情绪周期**：近 30~60 个交易日的连板高度、连板晋级率、昨涨停今日溢价率、情绪周期定位
- 【验收】盘中每分钟自动追加新点；支持鼠标联动十字线回溯历史拐点

### [ ] C-5 工作台 3：题材板块 & 涨停焦点全量盘口监控（核心）

- 【位置】`client-macos/src/pages/Sectors/`、`client-macos/src/pages/FocusMonitor/`
- 【整改】
  1. **题材板块页**：行业与概念（1:N）双视角切换、板块涨幅与主力资金（超大单/大单）净流入排行、近 5~10 日主线轮动热力图、点击板块下钻成分股与涨停前排
  2. **涨停焦点全量盘口页**（对应 `HUB-5`）：
     - 焦点池列表（涨停/炸板/连板/自选，50~150 只），实时展示封单金额、封成比、大单净额、开板次数与异动标记
     - 点击个股弹出/分栏展示：**实时买卖五档盘口 + 买一封单变动曲线 + 分笔大单成交明细流（按金额筛选、主动买/卖高亮）**
     - 支持盘后回放当日焦点股完整分笔与盘口轨迹
- 【验收】切换焦点股响应 `< 300ms`；盘中大单流与五档持续平滑更新，内存占用稳定

### [ ] C-6 工作台 4：选股推荐子模块 + macOS 原生能力

- 【位置】`client-macos/src/pages/Recommender/` + `client-macos/src-tauri/`
- 【整改】
  1. 承接原推荐系统的全部查询功能：今日 LLM 推荐卡片、模型 Top-20 候选、历史推荐回看、T+1 跟踪表现与（后续 F-6/F-7 的）组合净值/纯模型对照曲线；支持手动触发盘后 Worker 并查看步骤进度
  2. macOS 原生体验：重要异动（如焦点股炸板、大单扫板、盘后推荐就绪）触发 macOS 原生通知；可选菜单栏状态图标显示当日情绪摘要
- 【验收】覆盖原 `streamlit_app.py` 全部核心能力，无任何直连本地 SQLite 代码

---

## 历史裁定归档（2026-12-09 起全部 ❌ 作废，保留记录）

- ❌ **T-1（原 PyInstaller sidecar 架构定稿）**：已由远程 2C2G Go Server + 纯轻量客户端取代
- ❌ **T-2（`app/config.py` frozen 数据目录迁移）**：Python 仅运行在远程 Server 的常规环境，不再打 frozen 包
- ❌ **T-3（原“去 Streamlit 静态 SPA”）**：已升级并拆分为 `C-1 ~ C-6`（新定位扩展为四大工作台）；`streamlit_app.py` 已在 Phase 0 退役
- ❌ **T-4（PyInstaller spec 与隐藏导入）**：不再打包 Python 客户端，彻底规避 584MB 依赖与 `libomp`/`py_mini_racer` 动态库问题
- ❌ **T-5（本机 sidecar 生命周期管理）**：调度与常驻服务已迁至远程 2C2G Server（见 `HUB-2`）
- ❌ **T-6 / T-7（原含 sidecar 的 Tauri 壳与 350MB 体积预算）**：已由 `C-1`（`< 25MB` 纯轻量客户端）取代
- ❌ **T-8（客户端 Keychain 存 DeepSeek Key）**：DeepSeek Key 仅留远程 Server（见 `SEC-5`），客户端仅存 Server Bearer Token（见 `C-2`）
