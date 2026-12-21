# track-open-return Specification

## Purpose
TBD - created by archiving change stabilize-hub-and-quant-filters. Update Purpose after archive.
## Requirements
### Requirement: T+1 开盘价可实现收益与一字板不可买判定
系统 SHALL 在保留原 `pre_close` 基准收益的同时，计算 T+1 `open_price` 买入基准的 `open_max_return` 与 `open_close_return`，并标记 `is_buyable` 与 `buyability_reason`。

#### Scenario: K1 高开可买与一字涨停不可买
- **WHEN** T+1 分别出现普通高开可买、全天一字涨停不可买、开盘涨停但盘中开板回封及无同日行情四种场景
- **THEN** 可买样本 `is_buyable=1` 并准确计算 `open_max_return`/`open_close_return`；全天一字涨停 `is_buyable=0`、`buyability_reason="t1_one_word_limit_up"` 且开盘收益为 `null`（不计入可实现平均收益）；无行情保持 `null`

### Requirement: 板块涨停阈值集中配置与存量库无损迁移
系统 SHALL 将 ST/主板/创业科创/北交所涨停阈值抽离至 `app/config.py` 并支持环境变量覆盖，同时在 `init_db()` 中无损为存量 SQLite 表补齐新列。

#### Scenario: K2 阈值覆盖与存量 SQLite 自动迁移
- **WHEN** 通过环境变量覆盖涨停阈值，或对不含新列的旧 SQLite 数据库调用 `init_db()`
- **THEN** `get_limit_up_threshold` 生效新配置，旧库自动新增可空列且保留全部原有历史行

