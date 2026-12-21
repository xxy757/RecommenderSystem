# focus-ui-and-alert-polish Specification

## Purpose
TBD - created by archiving change add-kline-minute-and-ui-polish. Update Purpose after archive.
## Requirements
### Requirement: 盘后封单轨迹防脏点
系统 SHALL 使用行情时间格式化封单轨迹点，并在盘后休市（`phase == "closed"`）已存在收盘点后禁止因手动强刷追加盘后时钟时间点。

#### Scenario: P1 盘后重复强刷不追加盘后时钟点
- **WHEN** `phase == "closed"` 且个股已有收盘封单点后多次调用 `UpdateFocusStockData`
- **THEN** 最新五档与分笔正常更新，但 `SealHistory` 长度不增长且不出现晚于交易时段的本地时钟时间

### Requirement: 东财异动可读格式化与焦点页底栏防裁切
系统 SHALL 正确解析东财 3 字段异动（如 `8201` 火箭发射）的涨幅与可读中文说明，并确保客户端焦点页底部大单统计栏在标准窗口高度下完整可见不被裁切。

#### Scenario: P2 异动格式化与底栏布局约束
- **WHEN** 东财返回 3 字段火箭发射异动并渲染在右侧异动雷达，且客户端在 1280×800 及以上窗口打开涨停焦点页
- **THEN** 异动条目展示准确涨跌幅与易读中文明细（无原始逗号浮点串），底部 `.focus-metrics-bar` 完整可见

