# 30 · Tauri + PyInstaller Sidecar 客户端迁移

> 裁定：采用 Tauri 壳 + Python 后端以 sidecar 进程运行（2026-11-08 用户拍板，理由：为将来推广正规化）。
> 前置：10（安全）与 20（ML 整改）完成后进入本阶段。

---

## T-1 裁定固化：架构定稿

- 【架构】
  ```mermaid
  graph TB
    subgraph Tauri App (.app bundle)
      W[WKWebView 前端<br/>Vue/React + ECharts] --HTTP--> R{127.0.0.1:port}
      R --> F[FastAPI : port<br/>sidecar 进程]
      F --> DB[(SQLite<br/>~/Library/Application Support/)]
      F --> AK[akshare]
      F -.代理或直连.-> DS[DeepSeek API]
    end
  ```
- 【形态】PyInstaller onedir 打包 FastAPI+全部业务代码为 sidecar 二进制；Tauri 负责窗口、菜单、tray、自动更新
- 【端口】随机端口 + 启动握手（sidecar 选端口写 stdout，Tauri 读后注入前端），避免端口冲突
- 【验收】本文件经用户确认即为定稿；后续改动走变更记录

## T-2 数据目录迁移（第一刀，阻断项）

- 【位置】`app/config.py:31-37`
- 【问题】PROJECT_ROOT 相对路径在 frozen 下指向 _MEIPASS 临时目录（只读、每次启动变化）→ SQLite/model 路径全错，数据静默丢失
- 【整改】引入 frozen 感知：
  ```python
  if getattr(sys, "frozen", False):
      DATA_DIR = Path(os.environ.get("STOCKADVISOR_HOME", Path.home() / "Library/Application Support/StockAdvisor"))
  ```
  SQLite、LOG_FILE、MODEL_DIR 全部改从 DATA_DIR 派生；保留 env 覆盖
- 【验收】单测覆盖 dev/frozen 两态路径；`run_tests tests/test_config.py` 绿
- 【备注】用户长期要求 s42「不要 docker 镜像站满主磁盘」——本项与 docker 无关，数据落 Application Support 符合 macOS 惯例

## T-3 前端改造：去 Streamlit，静态 SPA

- 【位置】`streamlit_app.py`（退役）→ 新 `frontend/`（Tauri 前端工程）
- 【问题】Streamlit 不支持 frozen 打包；`streamlit_app.py:333,352` 直连 SQLite 破坏分层
- 【整改】Vue3 或 React + ECharts 重写页面（推荐列表/历史回看/市场情绪/跟踪表现四页起步）；数据全走 FastAPI HTTP；样式保留现有涨跌箭头、图例开关等要求（用户长期记忆 s20/s21）
- 【验收】四页渲染无 console error；`grep -r "sqlite3.connect\|from app\." frontend/` 为空
- 【备注】API 层已齐（recommendations/predictions/tracking/pipeline 端点），前端是纯消费方

## T-4 PyInstaller spec 与隐藏导入

- 【整改】编写 `stockadvisor.spec`：onedir 模式；hiddenimports 补 akshare 全量接口、lightgbm、sklearn、uvicorn；datas 带框架级数据文件；excludes 砍 pytest/streamlit 减体积
- 【验收】裸机（无 Python 环境）`./sidecar --selftest` 起服务、/health 200；产物 < 250MB
- 【备注】akshare 接口是动态 import，必须逐个列出，否则打包后在用户机运行时 ImportError

## T-5 sidecar 生命周期管理 ❓待裁定

- 【方案】a) Tauri 退出即杀 sidecar（简单）；b) 常驻 + 手动重启（调度器 scheduler.py 是否进客户端）
- 【问题】scheduler.py 每日 15:45 拉数——进客户端则用户不开 app 当天就没数据；不进则依赖服务端
- 【推荐】a + 调度移服务端（REL-4）：客户端打开时增量拉当日数据，不开就不拉
- 【验收】见 REL-4；Tauri 窗口关闭 sidecar 5 秒内退出（无孤儿进程，活动监视器验证）

## T-6 Tauri 工程搭建与壳功能

- 【整改】`npm create tauri-app`；壳功能：窗口（min size 1200×800）、菜单栏、dock icon、tray（可选）；前端 fetch 打 sidecar
- 【验收】`tauri build` 产出 .app；双击启动 → 窗口出现 → sidecar 拉起 → 数据渲染，全链路无人工干预
- 【备注】Tauri v2；Rust 工具链需安装（本机无，见 REL-2 前置）

## T-7 跨架构与体积

- 【整改】只打 arm64（用户圈 Apple Silicon）；universal2 体积翻倍暂不做
- 【验收】.app < 350MB；冷启动 < 5s（sidecar 起服务 + 前端首屏）

## T-8 DeepSeek 密钥路径（依赖 SEC-5 裁定）

- 【整改】按 SEC-5 裁定执行：服务端代理（推荐）或用户自带 key + Keychain 存储
- 【验收】客户端产物 strings 无 sk-；无 key 用户可看推荐列表（LLM 解读缺省展示「未配置」）
