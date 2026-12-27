# 2026-12-23 服务器核验

[设计](design.md) · [业务规则](specs/server-history/spec.md)

|场景|路径|入口|证据|
|---|---|---|---|
|S1|D1|server_history.py bootstrap|旧库 9 张基础表行数与 bit_xor(hash(row)) 逐表相同。历史日线原文件 SHA-256 两端均为 af208e7552dfe331f5ef7e64ea1f3495fd0569e35f085cd56cef2eb1add2767f。旧 SQLite 五表另存 123,015 行。|
|S2|B1|append_days|实际服务器直采 12 月 21、22 日。补后日线 10,475,167 行，三池覆盖 253 日共 759 组，按日、池、代码重复 0，覆盖数与行数不符 0。重跑返回 Already covered。缺页、完整空池、错误原文回滚见 tests/test_server_history.py。|
|S3|D4|source_files|服务器回读 1,842 份 JSON，含两个天梯快照。22 日涨停 36 只，涨停原因 36 条，非 ST 31 只。龙虎榜 243 日，板块成分仍为 21 日快照。|

服务器 voice-screen，/mnt/svc-vault/db/history/market.duckdb。Go 服务运行中，未重启或切换 state.db。未启用第二调度器，未改客户端数据读取。旧本地文件未删除。迁移时临时使用完整 history_build.py，最终部署文件只保留基础建表及原文读取，策略和模型不参与服务器运行。

12 月 22 日 603360 在东财 limit_up 中为 13.13 元、涨幅 -100%、金额 0、首封及末封时间空，昨日收盘 13.13 元。同花顺同日无日线或三池记录。再次请求东财 20261222 时 qdate 已为 20261223，因此仅用该返回佐证异常字段，交易日以已落库快照及[公司停牌公告](https://static.cninfo.com.cn/finalpage/2026-12-22/1225737099.PDF)核对。未修订东财历史记录。

本机相关 Python 与架构测试 46 项通过，Go 全包测试通过。架构门禁无违规、无法判断或治理错误，已有 debt 16 项。OpenSpec 严格校验和设计 4 图渲染通过。
