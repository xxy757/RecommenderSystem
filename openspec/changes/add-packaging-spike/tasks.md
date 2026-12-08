## 0. 前提

- [ ] 0.1 用户确认 [design.md](design.md) D1 版本（确认后在“设计确认”记录原话与日期）。确认前不开始第 1 节。

## 1. 实现

- [ ] 1.1 `packaging/sidecar_entry.py`：`--selftest` 参数；导入 `app` 前设置临时 `SQLITE_PATH`（D5）；5 项检查与 JSON 报告、退出码（D2–D4）。关联：需求“后台进程自检”“自检数据隔离”；`B_SELFTEST`、`B_CHECKS`、`D_TMP`、时序图。
- [ ] 1.2 `tests/test_sidecar_selftest.py`：汇总逻辑单测（一项 fail → `ok=false`、退出码 1、其余检查仍执行）。关联：场景“单项失败”。
- [ ] 1.3 `packaging/stockadvisor-sidecar.spec`：onedir、arm64、隐藏导入（akshare、uvicorn、lightgbm、sklearn）、收集 libomp / mini_racer / curl_cffi 本地库、排除 streamlit 与 pytest（D1、D8）。关联：`B_PYI`。
- [ ] 1.4 `packaging/build_sidecar.sh`：安装 PyInstaller 到 `.venv` 并构建；`.gitignore` 加入 `packaging/dist/`、`packaging/build/`（D8）。关联：`B_BUILD`。
- [ ] 1.5 `packaging/inspect_dist.sh`：`size`、`dylib_path`、`secret` 三项检查（D6）。关联：需求“打包产物约束”；`B_INSPECT`。

## 2. 验证

- [ ] 2.1 运行 `pytest tests/test_sidecar_selftest.py` 及全量测试，结果记入 verification.md。
- [ ] 2.2 构建产物并运行 `inspect_dist.sh`，记录体积与三项结果。
- [ ] 2.3 复制产物到临时目录，用 `env -i` 运行 `--selftest`（D7），记录完整 JSON 报告、各项耗时，以及 `data/stock_advisor.db` 修改时间前后对比。
- [ ] 2.4 （可选，owner：用户）在另一台 Mac 上运行同一产物的自检。
- [ ] 2.5 核对图、规格与实现一致，在 verification.md 写结论：PyInstaller 路线可行 / 不可行及下一步（修复项或评估 Nuitka）。
