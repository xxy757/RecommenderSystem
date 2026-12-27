# 滚动监控验收记录
2026-12-21，macOS 开发机，使用临时目录和业务库副本。见[设计与运行方法](design.md)。

|场景|图路径|实现|证据|
|---|---|---|---|
|S1|B_MARK → B_TIME|store/rolling.go RecordTouches、Rolling，engine/collector.go StartDay|TestRollingTouch、TestFocusCapture 通过，759 只、D3 续期至 D13、D14 退出、保留自选、旧报价不跨日|
|S2|B_CHECK|store/rolling.go SaveCloses、Rolling|TestGainDates、TestOnlyClosingPrices 通过，精确阈值、节假日、缺日和未收盘报价|
|S3|D_FILE → D_OUT|store/books.go AppendBooks、focus_archive.py import_history、import_pools、export|Go 集成测试、test_focus_files 通过，模拟历史文件和池接口，重复导出回读，分钟开收顺序正确|
|S4|D_GO|config.Load，provider.HiThink、EastMoneyProvider|TestSharedPath、TestUniverseAtomic、TestEastMoneyProviderPoolsSectorsTicksAndBreaker 通过，模拟分页中断、分组熔断、密钥头及代码前导零|
|S5|B_TAG → D_UI|EvaluateRolling、RecordTouches、handleFocusList、FocusMonitor|多原因留存、过期、缺日、盘中续期、归档隔离和筛选通过，见下文|

## 真实数据抽查
- 用 SQLite 数据文件及 WAL 的副本，调用 Rolling 回放 2026-12-08，当时 11 月 24 日至 12 月 7 日的历史涨停数据恢复 759 只。12 月 21 日启动前恢复 91 只。源库日期不连续，仅证明恢复逻辑。
- 13:09 至 13:10 上海时间，在隔离端口启动服务，关闭定时器，只执行预热。首次遇到东财清单和板块接口 EOF，原共享熔断导致涨停池被跳过。分组后清单仍失败，池和分笔正常。焦点接口返回 187 只，其中 83 只涨停、23 只炸板，合并历史后去重。两轮累计 278 条五档快照，回读覆盖 187 个代码，每条买卖各 5 档。分笔只抽取 6 只，共 1800 条，聚合出 112 条分钟记录。服务已停止。
- 全市场清单、板块、累计涨幅的实盘覆盖未验收。未配置同花顺密钥，在线历史导入和账号频率未实测。未验证全天完整度、2C2G 长跑、盘后定时联跑和模型效果。未合并旧库、未部署。

## 验证命令
- server-go 下 go test -race ./... 与 go vet ./... 通过。
- .venv/bin/python -m pytest tests -q 通过 86 项，30 条既有日期适配器弃用警告。
- Mermaid CLI 使用 Chrome 渲染五张图成功。
- openspec validate rolling-focus --strict --no-interactive 与 git diff --check 通过。

## 2026-12-23 S5 留池标签

- 截至 12 月 22 日收盘，voice-screen 部署前后 882 只股票代码、主触发原因、最近日期及到期日逐项相同。使用冷库独立按代码和类别取 12 月 8 日至 22 日最后触发日期，757 条与接口一致。历史信号反映曾触发，不作为收盘封板结论。12 月 18 日复盘仅核对原有归档行，未混入后续日期。
- Mac Chrome 1280×800 实连 Hub。882 行均有标签且无横向溢出。列表和详情可显示多条件，筛选涨停 496、炸板 263、累涨 466 只。炸板包含冷库 261 只及当期标签额外 2 只，三个集合可交叉。5 日及 10 日累涨共 634 条。截图在本机 data/remote-sync/focus-labels/labels-chrome-1280.png。
- Go indicators、store、engine、api 的 race 测试、go vet、项目 Chrome 模拟回归 8 组、前端与 Tauri 构建、架构检查、OpenSpec 严格校验及 5 张 Mermaid 图渲染通过。新版应用启动后服务端有 1 条 WS 连接。未进行交易时段压力验收。

|场景及层级|图路径|实现|证据|
|---|---|---|---|
|S6 实时与按需|B_ST D_ST|rebuildFocusLocked、UpdateFocusStockData|TestFocusExcludeST、TestFocusExcludeSTOnFirstBook 通过，覆盖自选、滚动、换日、按需、首笔和普通股|
|S6 归档|D_P|GetFocusListByDate|TestReplayExcludeST 通过，覆盖同日过滤、跨日清单替换、未来隔离和原池保留|

2026-12-23 macOS，S6 修复前实时返回 6 只、复盘 3 只，各预期 1 只。修复后定向测试和 Go 全套通过，OpenSpec 严格校验通过，Mermaid CLI 渲染 8 图。未部署。缺少当日名称和 ST 记录的旧数据不推断身份。

服务器只读抽查，2026-12-22 按当日 hub_stock_universe 名称核对 hub_focus_ticks 的 182 个不同代码，其中 14 只 ST。东财 hub_limit_pools 涨停 32 只，同花顺 limit-up-pool 36 只含 5 只 ST，非 ST 差集仅东财 603360。未写入生产或补采历史。
