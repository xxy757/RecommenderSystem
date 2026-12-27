# 实时刷新验收 · 2026-12-24

[设计与规则](design.md) · [行为规格](specs/live-focus/spec.md) · [改动前压测](../../../docs/research/2026-12-24-focus-speed/README.md)

|场景|节点|实现|证据|
|---|---|---|---|
|S1|B/Q|scheduler.Run、HotStore.ApplyFocusBook、TencentProvider|TestLiveBookAndTicksIndependent、TestChartOutageDoesNotBlockTencentBooks 通过。最终镜像在 15:00:25 至 15:06:02 记录 56 轮全市场、167 轮盘口，五档有效价格覆盖 100%。服务实测（本地留存）|
|S2|T|Collector.RefreshLiveTicks、liveState.batch、HotStore.ApplyLiveTicks|TestLiveBudget、TestParallelTicksCoverDistinctCodes、TestSelectedStocks 通过。15:04:19 起每约 3 秒只读比较各股最近分笔获取时间，45.9 秒内 881 只至少前进一次。逐轮结果（本地留存）|
|S3|H/C|WSHub.Selected、HubContext、FocusMonitor|8 组 Chrome 模拟场景连续通过 3 轮，含延迟 HTTP、换股、复盘、选中和未选中行同步。实连证据见下。|

## 线上范围

上海时间。voice-screen 运行 svc-hub:focus-live-v4-1224（6d9c9bece5a3），二进制 SHA-256 为 d46fa891e0a6ef74415cb41631100effe9c15ed77077f08383c90ddd4cd372df，与本机发布产物一致。保留 svc-hub:emside-1224 和加密卷内 runtime.cfg.before-focus-live-1224。监听仍为 127.0.0.1:18080，HTTP 焦点池与 WebSocket 无令牌请求均为 401，LUKS2 正常。线上参数 HUB_L1_INTERVAL_SEC=6、HUB_L3_INTERVAL_SEC=2。未引入工作区尚未发布的 ST 过滤与布局调整。上线后本地架构检查发现 live.go 多引用一个 provider 转发函数，已直接调用其原本转发到的 model.MarketPrefix。纯依赖调整不改变市场映射，未为此重启保有盘中状态的服务。

904 只焦点股中沪深 882 只。301611 的行情成交量为 0，未取得分笔。另 22 只北交所股票在观察期内均无成功分笔，东财接口有 EOF 和熔断。15:06 前的 7,153 次分笔尝试中 6,978 次非空、175 次失败或空，重复拉取不能当作新成交。当天 SQLite 截至 15:05:05 有 881 个分笔代码，14:53 后时间标签的记录共 56,618 条，涵盖多版服务。采集次数、唯一记录数均不能证明交易所逐笔完整性。

## 客户端实连

同一台 Mac，Chrome 1280×800 加载构建后的前端，经 SSH 隧道连接真实服务器。JSON 的 frames 依次为相对毫秒、频道、列表项数、分笔获取时间、盘口时间、分笔条数和消息长度。浏览器验收与原生钥匙串登录分开。

- 盘中早期版本选中 000158，26 次页面采样看到 10 个盘口时间、17 个分笔获取时间、9 种首行记录。盘中样本（本地留存）
- 修复双连接分组后，收盘前后约 52 秒的页面采样收到 24 帧列表、27 帧详情和 9 帧市场概览。列表推送中位间隔 1.998 秒，概览 5.973 秒。收盘时部分盘口为空。收盘样本（本地留存） · 收盘截图（本地留存）
- 最终版本 15:03 至 15:04 已收盘，仍在调度尾段。34 次页面采样记录 17 个分笔抓取时间，成交首行未变，接收 24 帧，未见页面脚本错误。未以收盘静态价格作为盘中变化证据。最终版样本（本地留存） · 最终版截图（本地留存）
- Mac App 已打包，使用本地临时签名并通过 codesign 严格校验。原生启动时出现系统钥匙串认证进程，未确认登录后持续连接。没有保存令牌、系统密码或带认证参数的 URL。

## 发布过程与限制

首版出现一次写库超时，V2 两个任务重复取同一批代码，发现后退回首版。V3 分离连接、修复分组并给写库预留时间。V4 隔离腾讯图表请求和快照的熔断状态。发布切换会短暂断开连接，未证明全天无遗漏。最终版抽查未见新增分笔写库超时，东财行业和概念请求仍有失败。未验证下一完整交易日或 15:15 归档任务。

Go 全量测试、go vet、API/行情源/调度/内存库/采集器竞态检查、TypeScript 检查、架构检查通过，架构检查保留 16 项既有记录。OpenSpec 严格校验通过。Mermaid CLI 渲染通过 3 张图。

## 同花顺使用核查

Go 的 HiThink.FetchUniverse 经 /api/meta/tickers/list 加载 A 股名录。服务器历史采集使用同花顺日 K 数据包、复权因子和专题数据等。只读查询 market.duckdb 得到 bars 10,475,167 条、pools 32,742 条，最新交易日为 2026-12-22。历史库还包含早期快照样本。服务器 14:47:34 试查[量价快照](https://fuyao.aicubes.cn/docs/api-reference/prices/)的 600519.SH、000001.SZ、002005.SZ，HTTP 200，业务码 0，3 条。此端点需 API Key，本次未接入实时调度。时间戳以毫秒编码不能证明逐笔撮合或毫秒延迟。
