# 验收报告 · XUE-20 组合级双基准回测与 LLM vs 纯模型 Top-3 对照实验（v0.4.0）

- **验收日期**：2026-12-21
- **关联票据**：[XUE-20](https://linear.app/xxxue/issue/XUE-20)（总纲 [XUE-22](https://linear.app/xxxue/issue/XUE-22)）
- **架构门禁**：`2026-12-21.6`（`violation=0, governance=0, unable=0, info=0, debt=16, runtime.ok=True`）

## 1. 自动化测试与门禁结果

| 检查项 | 结果 | 关键证据 |
|---|---|---|
| Python 全量 `pytest -q` | ✅ 238 passed | 含 `tests/test_backtest.py`（B1–B3、费率派生、跨日过滤、FastAPI 端点）、`tests/test_models.py`（8 表唯一约束）、`tests/test_architecture.py`（29 passed） |
| Go 全 10 包 `go test -race ./... && go vet ./...` | ✅ 全绿 | 含 `internal/store/backtest_test.go`（SQLAlchemy `DATE` 列兼容、缺表返回空、15bps 派生、空仓零扣费）与 `internal/api/backtest_test.go`（401/200/400） |
| 客户端 `tsc --noEmit` + `vite build` + Chrome CDP | ✅ 8/8 passed | 原有 `R2-1..R2-6` + `U1` + 新增 `B1`（`⌘5` 四曲线净值、KPI 对比条、`0%` ↔ `0.15%` 费率切换、T+1 开盘可买明细，零浏览器报错） |
| 架构门禁 `tools/architecture/check.py --json` | ✅ PASS (`2026-12-21.6`) | 新增 `model_ab_track_results` / `backtest_daily` 独占归属 `app.repository.backtest_repo`；17 项新契约 + 4 项兼容增量字段，0 违规、0 新债务 |
| OpenSpec 严格校验 | ✅ 22 passed, 0 failed | `openspec validate --all --strict --no-interactive` |

## 2. 真实历史离线回测与 Python/Go 跨端对账（B6）

在 `data/stock_advisor.db` **临时副本** + 只读 `data/history/market.duckdb` + 真实沪深 300 日线（`sh000300`，新浪主源）上执行完整历史回测（推荐日区间 `2026-05-08 .. 2026-12-15`，共 **20** 个有效交易日，原库 SHA-256 `83fbc28a70950a87` 逐字节未变）：

### 0 bps（无摩擦基准 · T+1 开盘等权买入 → 收盘卖出，剔除 T+1 一字涨停不可买）

| 策略 / 基准 | 有效日 | 可买/总样本（不可买） | 终值 NAV | 累计收益 | 最大回撤 | 日胜率 | 盈亏比 | 连板命中 | 超额 vs 涨停池 | 超额 vs 沪深300 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **LLM 精选** | 18 | 78/88 (10) | 0.8524 | -14.76% | -16.56% | 44.4% | 0.60 | 47.7% | -10.10% | -15.05% |
| **纯模型 Top-3 (可买过滤)** | 20 | 53/60 (7) | 1.0376 | +3.76% | -8.33% | 60.0% | 0.79 | 50.0% | +8.42% | +3.47% |
| **纯模型 Top-3 (原始参考)** | 20 | 53/60 (7) | 1.0981 | +9.81% | -8.92% | 60.0% | 0.93 | 48.3% | +14.48% | +9.52% |
| **全买涨停池基准** | 20 | 1,370/1,421 (51) | 0.9534 | -4.66% | -12.26% | 45.0% | 0.94 | 20.2% | — | -4.96% |
| **沪深 300 基准** | 20 | 20/20 (0) | 1.0029 | +0.29% | -5.75% | 50.0% | 1.05 | — | +4.96% | — |

### 15 bps（扣除双边 0.15% 费率）

| 策略 / 基准 | 终值 NAV | 累计收益 | 最大回撤 |
|---|---:|---:|---:|
| **LLM 精选** | 0.8294 | -17.06% | -18.19% |
| **纯模型 Top-3 (可买过滤)** | 1.0069 | +0.69% | -8.76% |
| **纯模型 Top-3 (原始参考)** | 1.0658 | +6.58% | -9.21% |
| **全买涨停池基准** | 0.9251 | -7.49% | -13.84% |
| **沪深 300 基准** | 1.0029 | +0.29% | -5.75% |

### 对齐重叠日 A/B 差异（18 个严格重叠交易日）

- **LLM 精选 vs 纯模型 Top-3 (可买过滤)**：0 bps 下累计收益差 **`-21.63%`**（LLM `-14.76%` vs 纯模型 `+6.87%`），日均差 `-1.27%`，胜率差 `-22.2%`，命中率差 `-6.0%`，最大回撤差 `-10.03%`；15 bps 下累计收益差 **`-21.08%`**。
- **LLM 精选 vs 纯模型 Top-3 (原始)**：0 bps 下累计收益差 **`-27.87%`**；15 bps 下 **`-27.16%`**。
- **注**：上述样本基于历史 18 个稀疏推荐日与旧版预测/旧 Prompt（且旧版未启用 v0.3.0 可成交性硬过滤与概率重校准），用于验证回测与 A/B 框架真实有效；后续须在新版本实盘持续跟踪 ≥4 周再作策略结论。

### Python vs Go 逐项对账与实测缺陷修复

- 首次跨端对账捕获了 Go `modernc.org/sqlite` 扫描 SQLAlchemy `DATE` 列为 RFC3339（`2026-05-08T00:00:00Z`）导致 `nextTradingDate` 误判为空的问题，已在 `server-go/internal/store/{sqlite.go,backtest.go}` 修复（`CAST(... AS TEXT)` + `normalizeDateOnly`）并补齐 `DATE` 列单测。
- 修复后 Python `BacktestService.get_summary` 与 Go `ColdStore.GetBacktestSummary` 在 `0bps` / `15bps`、全部 5 条策略、2 组 A/B 差异与 20 个交易日上 **100% 逐项一致**；Go `GetTrackingSummary` 准确过滤跨日脏行，返回全部 **54** 条合法跟踪记录。
- 实测捕获东财 `stock_zh_index_daily_em` 易发生 `RemoteDisconnected`，已将 `fetch_index_daily` 升级为新浪 `stock_zh_index_daily` 主源 + 腾讯/东财备源，20/20 交易日沪深 300 完整覆盖。

## 3. 基元律动 DeepSeek 实测结果

- 实测 `https://tokenrhythm.studio/v1` + `deepseek-v4.1-flash-1214`（内存临时测试，未修改 `.env` 亦未落盘密钥）：
  - 响应耗时 **1.73s**，`finish_reason=stop`，`reasoning_tokens=43`，`content` 输出标准 JSON 数组，被 `app/external/deepseek_client.py:parse_response` 正常解析（`parsed_count=1`），完全兼容现有推荐客户端。
