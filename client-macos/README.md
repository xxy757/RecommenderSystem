# StockAdvisor macOS Desktop Client (`client-macos`)

基于 **Tauri v2 + React 19 + TypeScript + Vite + ECharts** 构建的轻量 macOS 桌面客户端（无本地 Python sidecar，纯消费远程/本地 `server-go` REST & WebSocket 网关）。

## 连接已部署的真实远程后端（`voice-screen` 方案 A）

远程服务器上的 `svc-hub` 容器仅监听远程回环 `127.0.0.1:18080`（不暴露公网端口），本机客户端通过加密 SSH 隧道即可直接使用真实后端：

1. **开启 SSH 加密隧道**（在仓库根目录执行并保持终端开启）：
   ```bash
   ./deploy/tunnel-mac.sh
   # 将本机 http://127.0.0.1:8080 加密转发至 voice-screen 的 127.0.0.1:18080
   ```
2. **启动桌面客户端**（新开终端）：
   ```bash
   cd client-macos
   npm run tauri dev
   ```
   （若已打包 `.app`，可直接打开 `src-tauri/target/release/bundle/macos/StockAdvisor.app`。）
3. **配置鉴权 Token**：
   - 在客户端按 `⌘,` 打开 **设置**；
   - 选择预设 **`本地调试`（`http://127.0.0.1:8080`）**；
   - 从本机独占凭据文件 `~/.config/stockadvisor/voice-screen.env` 复制 `HUB_API_TOKEN` 填入并保存（存入 macOS Keychain，不落明文）；
   - 点击测试连接即可看到实时全市场总览、版本化情绪 `market.sentiment.v2`、题材板块与涨停焦点 L3 盘口。

## 本地开发、构建与复盘隔离验证命令

```bash
# 1. （可选）连本机自启 Go 数据中台调试
cd ../server-go && go run ./cmd/server

# 2. 启动 Tauri v2 桌面端开发模式（监听 127.0.0.1:1420）
cd ../client-macos
npm run tauri dev

# 3. 验证前端 TypeScript + Vite 生产构建
npm run build

# 4. 运行真 Chrome CDP 复盘隔离与防竞态 E2E 验证（10 项场景）
node scripts/verify_replay_isolation.mjs

# 5. 打包 macOS arm64 .app（产物位于 src-tauri/target/release/bundle/macos/StockAdvisor.app）
npm run tauri build
```

## 核心架构特性

- **零明文密钥**：服务端 `Bearer Token` 通过原生 Rust 命令写入 macOS **Keychain**（服务名 `com.stockadvisor.desktop`），`localStorage` 仅保存非敏感环境预设与主题偏好。
- **实时与复盘严格隔离（XUE-28）**：`HubContext` 拆分实时槽与复盘槽，全页面采用单调递增 `reqSeq` + `AbortController` 拦截迟到回包；历史模式下绝不回落实时行情或被旧 WebSocket 帧覆盖，并对缺失的五档盘口/分时/分布给出明确提示。
- **后端统一情绪口径（XUE-26）**：直接展示后端版本化指标 `market.sentiment.v2`（区分缺失 `null / 暂无数据` 与真实零分 `0.0 / 冰点`，支持切换 `v1` 对照）。
- **实时断线补齐**：WebSocket 断线采用指数退避（最大间隔 `4.2s`），重连成功后自动补拉当日实时情绪曲线、全市场总览与异动流。
- **七大工作台 + 全局快捷键**：
  - `⌘1` 全市场总览 / `⌘2` 集合竞价 / `⌘3` 市场情绪 / `⌘4` 题材板块 / `⌘5` 涨停焦点 / `⌘6` 龙虎榜 / `⌘7` AI 选股推荐 / `⌘,` 连接与设置
  - 股票行右键或 `⇧F10` 打开菜单。竞价和龙虎榜单击联动详情、双击进入个股。焦点行双击看日 K。双击图表放大，Esc 退出。
  - `⌘[` 与 `⌘]` 在工作台之间后退和前进。页面内筛选条件不随导航历史保存。
  - 在输入框外直接输入股票代码，或 `⌘K` 全局跳股 / `⌘\` 折叠右侧异动雷达 / `↑ ↓` 极速切股 / `Space` 仅看大单
- **macOS 原生能力**：统一融合标题栏（Overlay）、原生通知（炸板/大单扫板/盘后 Worker 完成）、可选菜单栏情绪摘要托盘。

## 同花顺短线工作台

- 侧栏 → 竞价，或右侧雷达的「竞价」。查看事件、匹配金额、量比及未匹配量。选择「所有股票」可查看没有异动的快照。
- 侧栏 → 龙虎，按净额、题材、区间或焦点过滤。焦点个股页的「龙虎榜」页签和「榜」标记可查近五个可用榜单日。
- 板块 → 板块联动，按行业、概念、地域、特色查看成分等权涨幅、涨停、炸板和竞价抢筹。搜索代码可反查所属板块，点击成员可跳转个股。

日期以各来源显示为准。待发布与数据缺失分别显示，不将重复事件的金额相加。
