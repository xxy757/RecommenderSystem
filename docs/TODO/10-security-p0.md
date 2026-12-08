# 10 · 安全整改与远程服务端鉴权（P0，上线前置硬条件）

> 历史背景：真实 DeepSeek API key（`sk-` 前缀）曾进入 git 历史 3 个提交（`e402927`、`d494e77`、`482806d`）。
> 2026-12-09 架构定稿为**国内 2C2G 远程 Server + macOS 轻量客户端**，服务端将直接暴露于公网或私网，因此新增 `SEC-6`（远程 API 鉴权与 CORS 收口）。

---

## [ ] SEC-1 吊销并更换 DeepSeek API key **owner:用户**

- 【位置】DeepSeek 开放平台后台（仅你能操作）
- 【整改】立即吊销泄露的旧 key，签发新 key；新 key 仅写入本机与远程 Server 的 `.env`，永不入库
- 【验收】旧 key 调用返回 401；新 key 走通一次 `call_deepseek`
- 【备注】第一优先——清理 git 历史救不了已泄露的 key，必须先换

## [x] SEC-2 .env 出库 + .gitignore 补全

- 【位置】`.gitignore`
- 【整改】
  1. `git rm --cached .env`（已完成，本地 `.env` 保留）
  2. `.gitignore` 已追加：`.env`、`.env.*`、`!.env.example`、`data/*.db*`、`app/data/*.db*`、`models/*.pkl`、`models/*.csv`
- 【验收】`git ls-files .env` 为空；`git check-ignore .env` 命中；`pytest tests/test_config.py` 全绿

## [ ] SEC-3 git 历史清理（filter-repo）

- 【位置】全仓库历史（涉及 `e402927`、`d494e77`、`482806d`）
- 【整改】
  1. `git filter-repo --path .env --path-glob 'data/*.db*' --path-glob 'app/data/*.db*' --path-glob 'models/*.pkl' --invert-paths`
  2. 重写后如推送远端需强推
- 【验收】`git log --all --oneline -- .env` 输出为空；`git grep -l "sk-" $(git rev-list --all)` 无业务 key 残留
- 【备注】会重写全部 commit hash，建议在推送公开/共享仓库前一次性执行

## [x] SEC-4 运行时数据与模型产物出库

- 【位置】`data/stock_advisor.db*`、`app/data/stock_advisor.db`、`data/test_stock_advisor.db`、`models/*.pkl`、`models/*.csv`
- 【整改】已 `git rm --cached` 全部 25 个运行产物并纳入 `.gitignore`（本地数据文件完好保留）；后续随 `SEC-3` 清理历史
- 【验收】`git ls-files data app/data models` 为空；`pytest tests/` 全绿

## [x] SEC-5 客户端密钥架构裁定（2026-12-09 最终定稿）

- 【位置】远程 Server `.env` / macOS 客户端
- 【裁定】采用**远程 Server 托管**模式：DeepSeek API Key 仅存放于 2C2G 远程云服务器的 `.env`，**绝不进入 macOS 客户端代码或二进制**；客户端仅保存连接远程 Server 的 Bearer Token（存 macOS Keychain）。
- 【验收】macOS 客户端产物中无任何 DeepSeek Key；服务端无 key 时非 LLM 监控功能照常运行

## [ ] SEC-6 远程服务端鉴权与 CORS 收口（新增，远程部署前置）

- 【位置】新 Go 网关中间件 + 现有 `app/main.py:104-110`、`app/api/pipeline.py`、`app/api/debug.py`
- 【问题】现有 FastAPI 的 `allow_origins=["*"]`，且 `/api/pipeline/run`、`/api/debug/db` 无任何鉴权——放国内云服务器会被扫描触发流水线或盗刷 LLM 额度
- 【整改】
  1. Go 网关统一强制校验 `Authorization: Bearer <API_TOKEN>`（WebSocket 握手同步校验 Token），除 `/health` 外全部接口需鉴权
  2. Python 侧 FastAPI 仅绑定 `127.0.0.1` 供本机/Go 内部调用（或作为 CLI Worker 运行，不对外暴露端口），关闭通配 CORS
  3. 配合 `OPS-2` 使用 HTTPS 或 Tailscale 加密链路，禁止明文 HTTP 传 Token
- 【验收】无 Token / 错误 Token 请求全部返回 `401`；外部公网无法直连内部 Python 端口
