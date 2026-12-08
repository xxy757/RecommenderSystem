# 设计与流程

## 设计确认

| 项目 | 内容 |
| --- | --- |
| 设计版本 | D1 |
| 状态 | ❌ 已作废（2026-12-09 改为远程 Server + 轻量客户端，不再打包 sidecar） |
| 对应规格 | [specs/desktop-packaging/spec.md](specs/desktop-packaging/spec.md) |
| 确认范围 | 尚未确认 |
| 用户确认依据 | 尚无。2026-11-19 会话中用户同意“初始化 OpenSpec 并为打包验证开第一个 change”，该同意针对建立 change，不等同于确认本设计。 |

## 背景结论（来自 2026-11-19 技术选型讨论）

| 项 | 结论 |
| --- | --- |
| 形态 | Tauri v2 外壳 + PyInstaller onedir 打包的 FastAPI 后台进程 |
| 前端 | React + TypeScript + Vite + Ant Design + ECharts |
| 分发 | 内部小范围，不上架、不公证，自签名 + `.dmg`；首次打开需在“隐私与安全性”中放行 |
| DeepSeek key | 每位用户在设置页自行填写，存钥匙串，**不打进安装包** |
| 架构 | 仅 arm64 |
| 备选 | 本 spike 失败时评估 Nuitka |

## 范围与非目标

目标：证明 `app/` 后端能被 PyInstaller 打成 arm64 onedir 产物，在不依赖本机 Python 环境的条件下完成自检，且体积达标。

非目标（本次 MUST NOT 实现）：Tauri 外壳与前端；数据目录迁移；随机端口握手与令牌鉴权；定时任务改造；代码签名与公证；对 `app/` 任何业务逻辑或配置的修改；自检中的自动重试、降级兜底、缓存或后台常驻。

最小实现约束：仅实现本设计的自检流程、产物检查和验收场景。不自行增加未被需求支持的业务分支、状态、自动重试、降级兜底、缓存、兼容层、后台任务或架构抽象；新增这些机制须先同步到本设计与规格。

## 业务流程图

```mermaid
flowchart TD
    B_BUILD["开发者执行构建脚本"] --> B_PYI["PyInstaller 生成 onedir 产物"]
    B_PYI -->|构建失败| B_FAIL_BUILD["记录缺失模块/库，结论：未通过"]
    B_PYI -->|构建成功| B_INSPECT["产物检查：体积 / 动态库路径 / 敏感文件"]
    B_INSPECT -->|任一项不达标| B_FAIL_INSPECT["记录违规项，结论：未通过"]
    B_INSPECT -->|全部达标| B_SELFTEST["在隔离环境运行 --selftest"]
    B_SELFTEST --> B_CHECKS["依次执行 5 项检查"]
    B_CHECKS -->|全部 pass，退出码 0| B_PASS["结论：PyInstaller 路线可行"]
    B_CHECKS -->|任一 fail，退出码 1| B_FAIL_RUN["记录失败检查与错误，结论：未通过"]
    B_FAIL_BUILD --> B_DECIDE["在 verification.md 写结论与下一步（修复或评估 Nuitka）"]
    B_FAIL_INSPECT --> B_DECIDE
    B_FAIL_RUN --> B_DECIDE
    B_PASS --> B_DECIDE
```

## 数据流图

```mermaid
flowchart LR
    D_SRC["app/ 源码 + .venv 依赖"] -->|模块与本地库| D_PYI["PyInstaller 分析与收集"]
    D_SPEC["packaging/stockadvisor-sidecar.spec"] -->|隐藏导入 / 排除项 / 动态库| D_PYI
    D_PYI -->|onedir 产物| D_DIST[("packaging/dist/stockadvisor-sidecar/")]
    D_DIST -->|文件清单、otool 输出| D_INSPECT["产物检查脚本"]
    D_INSPECT -->|检查结果| D_VER["verification.md"]
    D_DIST -->|可执行文件| D_RUN["--selftest 进程"]
    D_TMP[("临时目录 SQLITE_PATH")] <-->|空库读写| D_RUN
    D_EM["东方财富接口（经 akshare）"] -->|涨停池 DataFrame| D_RUN
    D_SYN["进程内合成样本"] -->|特征矩阵与标签| D_RUN
    D_RUN -->|JSON 报告 stdout + 退出码| D_VER
```

## 补充视图

自检进程内需要启动 HTTP 服务并自我请求，属于跨组件交互，补时序图：

```mermaid
sequenceDiagram
    participant CLI as --selftest 主线程
    participant SRV as uvicorn 服务线程
    participant EM as 东方财富接口
    CLI->>CLI: imports / lightgbm / mini_racer 检查
    CLI->>SRV: 在 127.0.0.1 空闲端口启动 app.main:app
    CLI->>SRV: GET / （在超时内）
    SRV-->>CLI: 200
    CLI->>EM: 拉取最近交易日涨停池
    EM-->>CLI: DataFrame
    CLI->>SRV: 请求停止
    CLI->>CLI: 输出 JSON 报告，按结果设置退出码
```

状态图：自检没有跨次运行的生命周期，不适用。ER 图：不新增或修改持久化实体，不适用。

## 节点不变量表

| 图节点／边 | 允许条件 | 禁止行为 | 错误码或状态 |
| --- | --- | --- | --- |
| B_INSPECT 体积 | `du -sk` 产物目录 ≤ 256000 KB | MUST NOT 为过线删除运行期必需模块 | 违规项 `size` |
| B_INSPECT 动态库 | 产物内所有 Mach-O 的依赖只指向 `@rpath`/`@loader_path`/`@executable_path`/`/usr/lib`/`/System` | MUST NOT 引用 `/opt/homebrew`、`/usr/local`、`.venv` 或用户目录 | 违规项 `dylib_path` |
| B_INSPECT 敏感文件 | 产物内无 `.env` 文件且无 `sk-` 开头的 key 字符串 | MUST NOT 打包 `.env`、`data/`、`models/` | 违规项 `secret` |
| B_CHECKS 每项检查 | 检查函数正常返回 | MUST NOT 自动重试；MUST NOT 把失败改记为 skip | `pass` / `fail` |
| B_CHECKS → 退出码 | 5 项均 `pass` | 有 `fail` 时 MUST NOT 返回 0 | 退出码 `0` / `1` |
| D_TMP | 自检时 `SQLITE_PATH` 指向新建临时目录 | MUST NOT 读写项目 `data/` 下的数据库 | — |

## 技术决策（编号裁定）

### D1. 打包工具与模式

裁定：PyInstaller 6.x，onedir 模式，目标架构 arm64。标识符：`packaging/stockadvisor-sidecar.spec`，产物 `packaging/dist/stockadvisor-sidecar/stockadvisor-sidecar`。禁止：MUST NOT 使用 onefile（每次启动解压，冷启动慢且临时目录不稳定）；MUST NOT 打 universal2。对应：B_PYI。

### D2. 入口与自检命令

裁定：新增 `packaging/sidecar_entry.py`，只提供 `--selftest` 一个参数；以对象方式加载 `app.main:app` 交给 uvicorn，避免字符串导入导致的隐藏导入问题。标识符：参数 `--selftest`，检查名 `imports`、`lightgbm`、`mini_racer`、`http_health`、`akshare_fetch`。禁止：MUST NOT 修改 `app/` 下任何文件；MUST NOT 在本 change 加入端口握手、令牌或常驻模式。对应：B_SELFTEST、时序图。

### D3. 自检报告格式

裁定：stdout 最后一行输出单行 JSON：`{"ok": bool, "elapsed_s": float, "checks": [{"name": str, "status": "pass"|"fail", "elapsed_s": float, "detail": str}]}`；全部 pass 退出码 0，否则 1。标识符：字段 `ok`、`checks[].status`。禁止：MUST NOT 引入 `skip` 状态；MUST NOT 自动重试失败检查。对应：B_CHECKS、场景“自检全部通过”“单项失败”。

### D4. 各检查的判定口径

裁定：
- `imports`：导入 `app.main`、`akshare`、`lightgbm`、`sklearn`、`curl_cffi`、`py_mini_racer` 均成功。
- `lightgbm`：进程内生成 200 行合成数据，训练 10 轮并预测，得到与输入行数相同的概率数组（验证 libomp 可加载）。
- `mini_racer`：执行 JS `1+1` 得到 `2`。
- `http_health`：在 127.0.0.1 空闲端口启动服务，5 秒内 `GET /` 返回 200。
- `akshare_fetch`：沿用 `app/external/akshare_client.py:fetch_limit_up_pool`，日期取 `app/utils/trade_date.py:get_effective_trade_date`；返回非空 DataFrame 为 pass。不变式：沿用函数自带的重试逻辑，自检层不再叠加重试。
标识符：同 D2 检查名。禁止：`lightgbm` 检查 MUST NOT 读取项目数据库或模型目录。对应：B_CHECKS。

### D5. 自检数据隔离

裁定：`--selftest` 启动时若未设置 `SQLITE_PATH`，则在导入 `app` 之前把它设为新建临时目录下的 `selftest.db`。标识符：环境变量 `SQLITE_PATH`（沿用 `app/config.py:SQLITE_PATH`，不变式：配置仍只从环境变量读取）。禁止：MUST NOT 读写项目 `data/stock_advisor.db`。已知限制：`app/config.py:MODEL_DIR` 不可通过环境变量覆盖，打包后会在产物内部创建空 `models/` 目录；本次不修，留给 T-2 数据目录迁移。对应：D_TMP。

### D6. 产物检查

裁定：新增 `packaging/inspect_dist.sh`，输出三项结果：`size`（≤ 256000 KB）、`dylib_path`（`otool -L` 扫描全部 `.so`/`.dylib`/可执行文件）、`secret`（`.env` 文件与 `sk-` 字符串扫描）。任一违规退出码 1。标识符：违规项名同上。禁止：MUST NOT 为通过检查而修改阈值，阈值变更须先改本设计。对应：B_INSPECT。

### D7. “无 Python 环境”的验证方式

裁定：把产物复制到临时目录，用 `env -i HOME=$HOME PATH=/usr/bin:/bin` 运行自检，且运行期间不激活虚拟环境；配合 D6 的动态库路径检查共同证明不依赖本机环境。可选：用户在另一台 Mac 上运行同一产物（owner：用户）。禁止：MUST NOT 以在项目目录内直接运行作为通过依据。对应：B_SELFTEST。

### D8. 构建依赖与产物落点

裁定：PyInstaller 仅作构建期依赖，由 `packaging/build_sidecar.sh` 安装到项目 `.venv`；`packaging/dist/`、`packaging/build/` 加入 `.gitignore`。排除项至少包含 `streamlit`、`pytest`。标识符：`packaging/build_sidecar.sh`。禁止：MUST NOT 把 PyInstaller 加入运行期依赖；MUST NOT 提交构建产物。对应：B_BUILD。

## 测试矩阵

| 场景 | 层级 | 断言要点 |
| --- | --- | --- |
| 自检全部通过 | 打包产物 + 隔离环境 | 退出码 0；JSON `ok=true`；5 项均 `pass` |
| 单项失败 | 单元测试（pytest） | 构造一项 `fail`，汇总 `ok=false`、退出码 1，其余检查仍执行 |
| 自检不触碰项目数据库 | 打包产物 | 运行前后 `data/stock_advisor.db` 修改时间不变；报告中库路径位于临时目录 |
| 产物体积 | 产物检查脚本 | `size` ≤ 256000 KB |
| 动态库路径 | 产物检查脚本 | 无 `/opt/homebrew`、`/usr/local`、`.venv` 引用 |
| 无敏感文件 | 产物检查脚本 | 无 `.env`；无 `sk-` 字符串 |
| 冷启动耗时 | 打包产物 | 记录 `http_health` 耗时，≤ 5 秒 |

## 未决问题

- 产物体积若超过 250MB，是否接受放宽阈值，还是先尝试裁剪依赖？（等实测数据出来再定）
