# StockAdvisor macOS Desktop Client (`client-macos`)

基于 **Tauri v2 + React 19 + TypeScript + Vite + ECharts** 构建的轻量 macOS 桌面客户端（无本地 Python sidecar，纯消费远程/本地 `server-go` REST & WebSocket 网关）。

## 开发与打包命令

```bash
# 1. 启动本地 Go 数据中台（另一个终端）
cd ../server-go && go run ./cmd/server

# 2. 启动 Tauri v2 桌面端开发模式（监听 127.0.0.1:1420）
cd ../client-macos
npm run tauri dev

# 3. 仅验证前端 TypeScript + Vite 生产构建
npm run build

# 4. 打包 macOS arm64 .app（产物位于 src-tauri/target/release/bundle/macos/StockAdvisor.app）
npm run tauri build
```

## 核心架构特性

- **零明文密钥**：服务端 `Bearer Token` 通过原生 Rust 命令写入 macOS **Keychain**（服务名 `com.stockadvisor.desktop`），`localStorage` 仅保存非敏感环境预设与主题偏好。
- **实时断线补齐**：WebSocket 断线采用指数退避（最大间隔 `4.2s`，确保 5 秒内恢复），重连成功后自动补拉当日实时情绪曲线、全市场总览与异动流。
- **五大工作台 + 全局快捷键**：
  - `⌘1` 全市场总览 / `⌘2` 市场情绪 / `⌘3` 题材板块 / `⌘4` 涨停焦点 L3 全量盘口 / `⌘5` AI 选股推荐 / `⌘,` 连接与设置
  - `⌘K` 全局跳股（支持输入任意 6 位代码按需直达 L3 盘口） / `⌘\` 折叠右侧异动雷达 / `↑ ↓` 极速切股 / `Space` 仅看大单
- **macOS 原生能力**：统一融合标题栏（Overlay）、原生通知（炸板/大单扫板/盘后 Worker 完成）、可选菜单栏情绪摘要托盘。
