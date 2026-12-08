> **❌ 已作废 / Superseded（2026-12-09）**
> 本 change 原用于验证“本机 PyInstaller sidecar 打包”路线。2026-12-09 架构已重定稿为 **「国内 2C2G 远程 Server（Go 实时采集网关 + Python 盘后 Worker）+ macOS Tauri v2 纯轻量桌面客户端」**，客户端不再内置 Python 环境，因此本 spike 正式取消，仅保留作历史记录。最新路线图见 [docs/TODO/00-README.md](../../../docs/TODO/00-README.md)。

## Why

计划把 StockAdvisor 做成 Mac 桌面 app（Tauri 外壳 + 用 PyInstaller 打包的 Python 后台进程，内部小范围分发、不上架）。整条路线最大的未知不在界面，而在 Python 后端能否被打成**不依赖本机 Python 环境**的可执行包：

- `lightgbm` 通过 `@rpath/libomp.dylib` 依赖 OpenMP 动态库，漏打即启动崩溃；
- `akshare` 动态导入大量接口，并依赖带本地库的 `py_mini_racer`（内嵌 V8）与 `curl_cffi`；
- 当前 Python 依赖约 584MB，体积预算为后台进程 ≤ 250MB。

这几项任何一项走不通，后续前端与外壳工作都要推倒重来，因此先做一次可行性验证（spike）。

## What Changes

- 新增后台进程打包入口与自检命令：`stockadvisor-sidecar --selftest` 在打包产物内依次验证依赖导入、LightGBM 训练与预测、V8 执行、HTTP 服务健康检查、一次真实涨停池拉取，输出 JSON 报告并以退出码表示成败。
- 新增 PyInstaller onedir 打包配置与构建脚本，只打 arm64。
- 新增产物检查：体积、动态库路径、是否混入 `.env` 或密钥。
- 在 `verification.md` 记录验证结论，作为是否继续走 PyInstaller 路线的决策依据。

明确不做：Tauri 外壳、前端、数据目录迁移（T-2）、启动握手与令牌鉴权、定时任务改造、代码签名与公证、任何 `app/` 业务逻辑修改。

## Capabilities

### New Capabilities

- `desktop-packaging`：后台进程的打包产物约束与自检行为。本次只覆盖可行性验证所需的自检与产物检查，后续 change（sidecar 运行时、dmg 发版）在此能力上扩展。

### Modified Capabilities

无。

## Impact

- 新增 `packaging/` 目录（入口脚本、spec、构建与检查脚本）；构建产物输出到 `packaging/dist/`、`packaging/build/`，加入 `.gitignore`。
- 开发环境新增构建期依赖 PyInstaller，不进入运行期依赖。
- 不改动 `app/`、数据库结构与现有 API。
- 设计入口：[design.md](design.md)。
