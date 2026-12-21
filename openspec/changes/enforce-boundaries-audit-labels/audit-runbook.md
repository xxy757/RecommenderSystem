# 标签审计运行说明

[审查结论](label-review.md) · [任务 XUE-24](https://linear.app/xxxue/issue/XUE-24) · [实现](../../../tools/label_audit/audit.py) · [回归测试](../../../tests/test_label_audit.py)

## 输入和命令

在隔离验收区根目录运行。安装根目录 requirements.txt 中的 DuckDB、pytest 等依赖。两个输入分别为含 stock_features 的旧 SQLite 业务库一致性快照、含 sessions、coverage、pools 的历史 DuckDB 已发布静态快照。不要传只有 hub_* 表的旧 Go 库。审计不需要网络、密钥或模型权重。

1. 对有写入的 SQLite，先通过 SQLite backup API 生成独立一致副本。保留未检查点的 WAL 内容，仅复制主文件可能漏记录。审计程序支持已经静止的 WAL 文件集合，不能替代对活跃库的在线备份。
2. 固定 DuckDB 输入，确保无待写入的 WAL，记录快照截止日和来源。用显式路径指定数据和输出。示例中的路径应指向本地封存快照。

```sh
.venv/bin/python tools/label_audit/audit.py \
  --sqlite /absolute/path/to/legacy.db \
  --duckdb /absolute/path/to/market.duckdb \
  --train-window-days 180 --output data/history/label-audit
.venv/bin/python -m pytest -q tests/test_label_audit.py
```

3. 先看 summary.json 的输入校验、完整性和日期对照，再看 candidates.csv 中每个交易日和代码的旧标签、推定旧日期、同源对照及候选依据。旧库的日期只是一种重建假设。differences.csv 还包含原未标注行，不能直接把总数当成错标数。跟踪和模型窗口分别见 tracking.csv 和 models.csv。
4. 相同输入文件、参数和规则重复执行会核对并复用批次。物理文件、边车文件或训练窗口改变可能导致批次号变化。旧目录中不另放手工文件。保留结果和来历，正式训练和跟踪仍指向原始库。

## 本次独立核验

本地只读备份和已有历史市场文件生成了 [la-f4ae66daf84816e2](../../../data/history/label-audit/la-f4ae66daf84816e2/summary.json)。结果只放在验收区的 Git 忽略目录。源数据库未复制给 Pi，也未打入交付补丁。核验者分别读取原始分页 JSON 和历史库，按市场日历相邻日期与旧逻辑的十自然日窗口交叉核对。对每只股票检查旧标签、候选标签、目标日、推定旧日、同一来源在两个日期的结果和差异标记。另查相同日期的旧库涨停记录，核对四个同日差异。

|用途|文件|
|---|---|
|全量候选，按股票代码文本读取|[candidates.csv](../../../data/history/label-audit/la-f4ae66daf84816e2/candidates.csv)|
|67 条原标签变化及 137 条补值候选|[differences.csv](../../../data/history/label-audit/la-f4ae66daf84816e2/differences.csv)|
|日期与证据边界|[tracking.csv](../../../data/history/label-audit/la-f4ae66daf84816e2/tracking.csv)|
|版本窗口与时间疑点|[models.csv](../../../data/history/label-audit/la-f4ae66daf84816e2/models.csv)|

## 适用边界

- 当前使用市场库的交易日序列。序号连续不代表源端从未整日漏采，需要用独立交易日历对账。遇到非连续序号、重日或缺少下一交易日，候选不能当成正常负例。
- 完整池中未命中只描述成员资格。停牌、价格缺失、无法成交不在本批重新定价范围内。
- 不加载 pickle。模型版本日与输入样本日窗口交集只表示可能相关。未核实实际加载日志或训练明细前，不能据此断言收益或线上模型受影响。
