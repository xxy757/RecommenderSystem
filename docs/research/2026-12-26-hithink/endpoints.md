# 接口覆盖清单

2026-12-26 14:53 服务器只读检查。依据[同花顺聚合文档](https://fuyao.aicubes.cn/llms-full.txt)枚举 A 股、指数、名录、资讯 REST 路径。成功响应包括空列表、分批、不同交易日及不同查询参数，不能等同已覆盖全市场历史。数据包下载另外计入日线和复权主表。 共 61 个路径，扩展批次成功读取 39 个路径，1,958 份。

|路径（省略 /api/）|状态|成功响应数|
|---|---|---:|
| `a-share-index/baseinfo/new-concepts` | 官方标注端内使用 | — |
| `a-share-index/capital-flow/intraday` | 官方标注端内使用 | — |
| `a-share-index/catalog/ths-index-list` | 已取样或分批保存 | 4 |
| `a-share-index/constituents/ths-index-list-by-stock` | 已取样或分批保存 | 56 |
| `a-share-index/constituents/ths-stock-list` | 已取样或分批保存 | 1 |
| `a-share-index/prices/historical` | 使用对应批量接口 | — |
| `a-share-index/prices/historical-batch` | 已取样或分批保存 | 145 |
| `a-share-index/prices/snapshot` | 已取样或分批保存 | 28 |
| `a-share/auction/short-term-benchmark` | 已取样或分批保存 | 5 |
| `a-share/auction/snapshot` | 已取样或分批保存 | 56 |
| `a-share/calendar/trading-days` | 已取样或分批保存 | 1 |
| `a-share/capital-flow/historical` | 官方标注端内使用 | — |
| `a-share/capital-flow/intraday` | 官方标注端内使用 | — |
| `a-share/capital-flow/snapshot` | 官方标注端内使用 | — |
| `a-share/corporate-actions/adjustment-factors` | 日线、复权走数据包，未另存全部衍生周期 | — |
| `a-share/financials/balance-sheets` | 使用对应批量接口 | — |
| `a-share/financials/balance-sheets-batch` | 已取样或分批保存 | 97 |
| `a-share/financials/cash-flow-statements` | 使用对应批量接口 | — |
| `a-share/financials/cash-flow-statements-batch` | 已取样或分批保存 | 97 |
| `a-share/financials/income-statements` | 使用对应批量接口 | — |
| `a-share/financials/income-statements-batch` | 已取样或分批保存 | 97 |
| `a-share/financials/indicators` | 已取样或分批保存 | 1 |
| `a-share/high-frequency/historical` | 官方标注端内使用 | — |
| `a-share/high-frequency/intraday` | 官方标注端内使用 | — |
| `a-share/ipo/calendar-list` | 已取样或分批保存 | 6 |
| `a-share/prices/historical` | 日线、复权走数据包，未另存全部衍生周期 | — |
| `a-share/prices/historical-batch` | 日线、复权走数据包，未另存全部衍生周期 | — |
| `a-share/prices/snapshot` | 已取样或分批保存 | 1 |
| `a-share/special-data/abnormal-monitor-list` | 已取样或分批保存 | 27 |
| `a-share/special-data/anomaly-analysis-list` | 已取样或分批保存 | 1 |
| `a-share/special-data/anomaly-analysis-stock` | 已取样或分批保存 | 1 |
| `a-share/special-data/auction-opportunity-dates` | 已取样或分批保存 | 1 |
| `a-share/special-data/auction-stock-opportunities` | 已取样或分批保存 | 206 |
| `a-share/special-data/chip-shape-dates` | 官方标注端内使用 | — |
| `a-share/special-data/chip-shape-stocks` | 官方标注端内使用 | — |
| `a-share/special-data/dragon-tiger-department-classic-record` | 已取样或分批保存 | 274 |
| `a-share/special-data/dragon-tiger-department-history` | 已取样或分批保存 | 277 |
| `a-share/special-data/dragon-tiger-list` | 已取样或分批保存 | 10 |
| `a-share/special-data/dragon-tiger-stock-institution` | 已取样或分批保存 | 69 |
| `a-share/special-data/hot-stock-list` | 已取样或分批保存 | 2 |
| `a-share/special-data/hot-stock-list-history` | 已取样或分批保存 | 5 |
| `a-share/special-data/hot-stock-rank-trend` | 已取样或分批保存 | 1 |
| `a-share/special-data/limit-break-pool` | 已由历史主表保存 | — |
| `a-share/special-data/limit-down-pool` | 已由历史主表保存 | — |
| `a-share/special-data/limit-up-ladder` | 已取样或分批保存 | 1 |
| `a-share/special-data/limit-up-pool` | 已由历史主表保存 | — |
| `a-share/special-data/limit-up-statistics` | 已取样或分批保存 | 5 |
| `a-share/special-data/skyrocket-list` | 已取样或分批保存 | 2 |
| `a-share/special-data/turnover-prediction-snapshot` | 官方标注端内使用 | — |
| `a-share/valuations/snapshot` | 已取样或分批保存 | 56 |
| `meta/tickers/list` | 已取样或分批保存 | 2 |
| `meta/tickers/search` | 按需搜索，已保存名录 | — |
| `news/anomaly/analysis` | 已取样或分批保存 | 5 |
| `news/article/detail` | 已取样或分批保存 | 60 |
| `news/events/search` | 官方标注端内使用 | — |
| `news/flash/list` | 已取样或分批保存 | 3 |
| `news/flash/refresh` | 已取样或分批保存 | 3 |
| `news/notice/detail` | 已取样或分批保存 | 69 |
| `news/notice/list` | 已取样或分批保存 | 69 |
| `news/stock/timeline-list` | 已取样或分批保存 | 67 |
| `news/topic/hot-list` | 已取样或分批保存 | 147 |
