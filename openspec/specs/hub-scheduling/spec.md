# hub-scheduling Specification

## Purpose
TBD - created by archiving change unify-hub-indicators-replay. Update Purpose after archive.
## Requirements
### Requirement: 全市场股票池持久化缓存
系统 SHALL 将全市场股票代码表持久化至 `hub_stock_universe`，并在 Go 服务重启时于 3 秒内恢复 L1 扫描，同时保留资金流缺失为 `NULL`。
#### Scenario: H1 S_CACHE 重启秒级恢复
- **WHEN** `hub_stock_universe` 已持久化全市场清单，Go 重启并执行 `Scheduler.Run`
- **THEN** 启动恢复直接装载 `HotStore` 代码表供 L1 扫描，无需重翻 55 页上游清单，缺失资金流仍保持 `null`

### Requirement: Python Worker 复用中台数据
系统 SHALL 支持 `run_pipeline.py --from-hub` 从 Go 中台已落库表读取当日涨停与情绪数据，禁止在 `--from-hub` 模式下回落调用 AKShare。
#### Scenario: H2 W_HUB 零 AKShare 复用与缺失显式失败
- **WHEN** 以 `--from-hub` 运行流水线，分别输入已发布完整池、已发布完整空池与缺失当日中台数据
- **THEN** 前两者零 AKShare 调用完成数据入库并进入下游；缺失当日数据时 Step 1 显式失败且不调用 AKShare

### Requirement: 单一调度收口
系统 SHALL 默认关闭 FastAPI 内置调度器并废弃独立 `scheduler.py`，确保全系统仅由 Go 中台统一调度。
#### Scenario: H3 W_RUN 禁止重复定时器
- **WHEN** 以默认配置启动 FastAPI `lifespan` 或直接调用 `scheduler.py`
- **THEN** FastAPI 不启动 `BackgroundScheduler`，`scheduler.py` 拒绝运行并给出迁移到 Go 调度器的提示

