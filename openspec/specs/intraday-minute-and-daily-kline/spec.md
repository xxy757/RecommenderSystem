# intraday-minute-and-daily-kline Specification

## Purpose
TBD - created by archiving change add-kline-minute-and-ui-polish. Update Purpose after archive.
## Requirements
### Requirement: 当日分时与 320 日前复权日 K 接口（含 Failover 与复盘隔离）
系统 SHALL 提供 `GET /api/v1/market/minute/{code}` 与 `GET /api/v1/market/kline/{code}`（默认 `days=320`、上限 `640`、默认前复权 `qfq`），支持腾讯主源与 TDX TCP 备源自动 Failover，并在历史复盘或 `readonly=true` 模式下严格零外网/零写库副作用且按 `<= date` 截断。

#### Scenario: K1 实时拉取与历史只读截断
- **WHEN** 实时模式请求某股 320 日前复权 K 线，随后以历史复盘日期或 `readonly=true` 再次请求
- **THEN** 实时模式返回按日期升序排列的 K 线并持久化至 `hub_kline_daily`；历史或只读模式仅读冷库且绝不返回晚于目标日期的 K 线、零上游调用

### Requirement: 重点监控池一年日 K 线自动补齐
系统 SHALL 为重点监控池成员（涨停、炸板、自选及累计涨幅达标股）自动补齐并持久化约 1 年（320 交易日）前复权日 K 线至 `hub_kline_daily`，已满足覆盖的标的跳过不重复请求。

#### Scenario: K2 重点池自动补齐与增量跳过
- **WHEN** 焦点池包含新入池股与库内已有 >=240 根最新日线的股票并执行 `BackfillFocusKlines`
- **THEN** 仅对缺失历史的焦点股拉取 320 日前复权 K 线入库，已齐备股票零重复请求，且 `hub_daily_bars` 未被改写

### Requirement: 涨停焦点三态图表切换（分时 / 日K / 封单轨迹）
客户端 SHALL 在涨停焦点中心卡片默认展示标准 A 股分时图（价格 + VWAP 均价 + 昨收基准 + 分钟成交量），支持切换至前复权日 K 线（MA5/MA10/MA20/MA60 + 成交量 + 默认视野近 90 日可缩放至 320 日）与原有封单轨迹，并全程防切股/切日竞态。

#### Scenario: K3 三态切换与防竞态渲染
- **WHEN** 用户在实时或历史复盘模式下切换股票与 `分时 / 日K / 封单轨迹` Tab
- **THEN** 图表严格匹配当前选中股票与日期，迟到响应自动丢弃，历史复盘日 K 不展示未来日期

