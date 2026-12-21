# tdx-failover Specification

## Purpose
TBD - created by archiving change stabilize-hub-and-quant-filters. Update Purpose after archive.
## Requirements
### Requirement: 通达信 TCP 二进制协议适配与节点择优
系统 SHALL 提供纯 Go 通达信 TCP 行情与分笔 Provider（`tdx_tcp`），支持配置主机列表、测速择优与断线自动切换节点，并惰性建连不阻塞服务启动。

#### Scenario: T1 协议编解码与五档分笔解析
- **WHEN** `TDXProvider` 连接本地模拟 TDX TCP 服务并请求多只股票五档行情、大盘指数与个股当日分笔成交
- **THEN** 正确完成握手与 zlib 解压，返回准确的五档买卖价量、GBK 中文名称及带大单标记的 `model.FocusTick`

#### Scenario: T2 测速择优与断线自动切换
- **WHEN** 配置多个 TDX 节点（含不可达节点、高延迟节点与健康节点），或在会话中途发生 TCP 断开/EOF
- **THEN** 自动优选可用最快节点，断线时自动切换至备用节点完成查询并更新健康状态

### Requirement: 环境变量切换与主源熔断自动 Failover
系统 SHALL 支持通过 `HUB_TDX_MODE`（`off` / `auto` / `tdx_only`）控制备源策略，并在 `auto` 模式下于主源失败或熔断时无感切换至 TDX 拉取五档与分笔。

#### Scenario: T3 主源熔断自动切换 TDX
- **WHEN** `HUB_TDX_MODE=auto` 且主源返回错误或 `ErrCircuitOpen`
- **THEN** `FailoverQuoteProvider` 与 `FailoverHubProvider` 自动调用 `TDXProvider` 返回有效五档/分笔结果，同时 `/health` 暴露主备源健康状态

#### Scenario: T4 显式模式控制与双源失败透传
- **WHEN** `HUB_TDX_MODE=off` 且主源失败，或 `HUB_TDX_MODE=auto` 且主备源同时失败
- **THEN** `off` 模式绝不触发 TDX；双源均失败时明确返回错误而不伪造空数据

