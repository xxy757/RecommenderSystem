# 第二批操作说明

[验收记录](verification.md) · [交接契约](design.md) · [Linear 大纲](https://linear.app/xxxue/issue/XUE-22)

## 读取与发布

- 同一日期和修订的请求文件按参数隔离，合法重跑复用已校验产物。输入发生变化时使用新修订号，勿原地修改已发布版本。历史批次由 batches/current.json 定位；不存在指针的旧目录仍支持只读，错误指针应显式报错。
- 同步到 SQLite 时，hub_snapshots 保存交易日、数据集、来源、版本、可见时间、质量与内容。hub_current 指向完整版本。实时质量需要同时读取最新观测，不能把仍有历史值解释为本轮完整。当天 15:00 前池的 is_final 为 false，不能作收盘标签。股票清单没有资金流时字段允许为 null，已观测零值仍为数值 0。
- Go Worker 的每日准入依据是当日已就绪的日线版本。结果按任务、日期和快照保留在 hub_runs。进程退出、步骤状态和整体状态分别记录。重启复用终态，分笔导出缺失单独上报。CLI 自带 --snapshot-id 时会核验日期和当前指针。XUE-15 尚未把旧 Python 采集路径全部改成读取同一份归档，不能把准入保证解释为所有业务步骤已完全复用中台。
- 回退应同时指定原先同步的 SQLite 文件，不能只切文件指针。下列为隔离部署后的命令示例，运行前明确目标目录、日期和快照。保留原始文件、版本目录和 SQLite 一致备份。文件和 SQLite 不是一个数据库事务，当前故障测试针对能被进程捕获的异常，未证明突然断电时跨介质自动恢复。

```sh
.venv/bin/python history_build.py --end 2026-12-18 --revision r1 --raw-root /path/to/raw --sync-db /path/to/test.db
.venv/bin/python history_build.py --end 2026-12-18 --revision r2 --raw-root /path/to/revised --sync-db /path/to/test.db
.venv/bin/python history_build.py --end 2026-12-18 --revision r1 --sync-db /path/to/test.db --rollback
.venv/bin/python history_view.py
```

## 标签与模型

1. [第一批审计](../enforce-boundaries-audit-labels/audit-runbook.md)保留原始标签和独立候选。显式设置 STOCK_LABEL_BATCH 指向已复核的批次目录，包含 summary.json 和 candidates.csv。无效版本不允许静默换源。选定静态批次后训练只使用其覆盖的样本，不能拿同一份旧批次无限期运行。
2. 取消该变量恢复数据库读取。数据库路径按精确目标日核实完整清单，旧库仅在没有该日清单时使用真实下一交易日的既有池记录作为兼容证据。只有明确完整空池才可给全体判负。存量错日标签仍保留，研究读取不会跳到另一有数日。旧错日跟踪行保留为证据，不参与正式统计。
3. 交易日采用当前 Go、Python 对齐的 2025–2027 基础日历和 HUB_HOLIDAY_FILE 覆盖。超出范围不以涨停记录推测下一交易日。历史 DuckDB 中更长的市场日期序列仍用于历史回放。扩展正式训练年份时需先补相应交易所日历。
4. 新训练使用预测日前的历史样本，标签目标日不可超过查数日。按日期累计边界分为约 70%、10%、20%，再剔除前两段中目标日触及下一段的样本。空段不拆交易日凑数。留出单类时 AUC 不可用。预测入口选择合格的 model_YYYYMMDD.pkl，文件名版本日不能证明当时的实际公布时间。
5. 新旧读源的切换不自动替换已训练模型。正式重训前要复核四条同日来源差异、候选版本授权范围、跟踪收益口径和训练时可见性。没有重跑或覆盖用户现有业务文件。

## 本地检查

```sh
.venv/bin/python tools/architecture/check.py --json
.venv/bin/python -m pytest tests -q
(cd server-go && go test -race ./... && go vet ./...)
(cd client-macos && ./node_modules/.bin/tsc --noEmit && ./node_modules/.bin/vite build)
openspec validate publish-snapshots-and-align-training --strict --no-interactive
```
