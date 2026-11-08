# 10 · 安全整改（P0，发版前置硬条件）

> 现状实锤：真实 DeepSeek API key（sk- 前缀，35 字符）已进 git 历史 3 个提交
> （e402927、d494e77、482806d），且 `.env` **当前仍被 git 追踪**，`.gitignore` 未排除。
> 另有 `data/*.db`、`models/*.pkl` 运行时产物也被追踪。

---

## SEC-1 吊销并更换 DeepSeek API key **owner:用户**

- 【位置】DeepSeek 开放平台后台（仅你能操作）
- 【整改】立即吊销泄露的 key，签发新 key；新 key 只写入本地 `.env`，永不入库
- 【验收】旧 key 调用返回 401；新 key 走通一次 `call_deepseek`
- 【备注】这是第一优先——清 git 历史也救不了已泄露的 key，必须先换

## SEC-2 .env 出库 + .gitignore 补全

- 【位置】`.gitignore:9-10`（当前只有 .venv/ venv/）
- 【整改】
  1. `git rm --cached .env`
  2. `.gitignore` 追加：`.env`、`.env.*`、`!.env.example`、`data/*.db*`、`models/*.pkl`、`models/*.csv`
- 【验收】`git ls-files | grep -E '^\.env$'` 为空；`git check-ignore .env` 命中；新 clone 后 `pytest tests/test_config.py` 仍绿（config 有默认值兜底）

## SEC-3 git 历史清理（filter-repo）

- 【位置】全仓库历史（涉及 e402927、d494e77、482806d）
- 【整改】
  1. `git filter-repo --path .env --invert-paths`（如需连 db/pkl 一起清：`--path-glob 'data/*.db*' --path-glob 'models/*.pkl'` 同条命令）
  2. 重写后强推 / 通知协作者重新 clone
- 【验收】`git log --all --oneline -- .env` 输出为空；`git grep -l "sk-" $(git rev-list --all)` 无业务 key 残留
- 【备注】filter-repo 会重写全部提交 hash——放在所有分支合并完成后、发版前做一次即可，别反复做

## SEC-4 运行时数据与模型产物出库

- 【位置】`data/stock_advisor.db*`、`app/data/stock_advisor.db`、`data/test_stock_advisor.db`、`models/`（在 SEC-2 的 ignore 范围内）
- 【整改】`git rm --cached` 上述路径；随 SEC-3 一并清理历史
- 【验收】`git ls-files` 中无 `.db` / `.pkl`；新 clone 后 `init_db()` 自动建空库、流水线可从零跑通
- 【备注】db 里目前无用户隐私（仅行情/特征/推荐记录，已抽表核实），出库目的是工程卫生而非隐私

## SEC-5 客户端密钥架构决策（连接 T-8 / REL-4）

- 【位置】`app/external/deepseek_client.py`、`app/config.py`（DEEPSEEK_API_KEY）
- 【整改】Tauri 发版形态下 key **不得**打进客户端（PyInstaller 字符串常量用 strings 即可提取）。两个方案过单时裁定：
  - a) 轻量服务端代理所有 LLM 调用（推荐，配合 REL-4）
  - b) 每个用户自带 key，客户端提供填写界面（key 存本机 Keychain）
- 【验收】客户端二进制中 `strings | grep sk-` 无任何真实 key；无 key 用户也能使用非 LLM 功能
