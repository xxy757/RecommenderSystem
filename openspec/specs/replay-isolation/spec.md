# replay-isolation Specification

## Purpose
TBD - created by archiving change unify-hub-indicators-replay. Update Purpose after archive.
## Requirements
### Requirement: 历史与实时查询时点绑定
系统 SHALL 使市场总览、情绪分时、多日情绪窗口、板块及成分、焦点列表与焦点详情均严格绑定请求交易日、证券代码与指标版本，历史缺失明确返回 `missing_fields`。
#### Scenario: R1 API_REP 历史查询与只读零副作用
- **WHEN** 客户端或只读研究端以历史日期或 `readonly=true` 请求总览、行情、板块成分与焦点详情
- **THEN** 服务端仅读取冷库对应日期切片或内存只读投影，不调用上游 Provider 刷新、不写 `hub_stock_sector_map`、不用实时行情填补历史，并在历史焦点详情显式返回 `orderbook_available: false`

### Requirement: 客户端防竞态与复盘隔离
系统 SHALL 在客户端按 `(mode, trade_date, code, version, req_seq)` 校验所有异步响应与 WebSocket 帧，历史模式下绝不混入实时状态。
#### Scenario: R2 UI_CTX 竞态与切回实时恢复
- **WHEN** 依次触发“先选 A 再选 B 且 A 迟到”“实时切历史后旧 WS 到达”“历史 D1 切 D2 且 D1 迟到”“历史分笔有值而五档缺失”以及“切回实时”
- **THEN** 界面始终仅显示当前所选标的与日期的数据，历史模式不显示实时价格并对缺失五档给出明示，切回实时后 WS 订阅与更新恢复正常

