|场景|节点|锚点|验证|
|---|---|---|---|
|买卖和中性|B、P|FetchStockTicks|接口单测检查方向和大单，样本回放检查一致性|

2026-12-24 本地验收。TestEastMoneyProviderPoolsSectorsTicksAndBreaker 在修正前失败，修正后 go test ./... 全部通过。OpenSpec 严格校验通过，mmdc 成功渲染两图。

用 [重建脚本](replay.go.txt) 还原旧解析值 B→1、S→2、中性→4，经本地 HTTP 模拟服务进入修复后的 FetchStockTicks。用 [原匹配脚本](../../../docs/research/2026-12-24-feed-test/match.py) 比对平安银行两侧各 150 条，唯一近似匹配 138 组中 94 组同为 B，44 组同为 S。未取得原始码，不能作为交易所真值。

盘中追加 3 轮，每轮 600519、002005、000001 各取 150 条。通达信均返回，东财 details/get 均 EOF。另测两只股票的 details/sse 均空响应。未验证新鲜实盘数据，未回填或部署。

## 2026-12-24 服务器部署

14:20:18（上海时间）在 voice-screen 更新 svc-hub。基于 b8e8ccf 的独立目录仅加入 eastmoney.go 和 provider_test.go 的方向修复。补齐同版本 tests/fixtures 后 go test ./... 通过。沿用原配置，未回填历史。

- 镜像 svc-hub:emside-1224（b6ba83fbeeb5），旧镜像保留为 svc-hub:before-emside-1224（ed5b84b1add9）。
- 本机构建与线上进程二进制 SHA-256 均为 3871e4f434397551ba0c2dd1fceef59715256d518756370d8a1142d6643d1446。
- 启动后 4 秒与 67 秒均为 ok，行情 5588、焦点池 904、WS 1，与部署前一致。67 秒时容器自动重启 0 次。
- 东财分笔 14:20:26 有成功请求，随后再次熔断。腾讯和通达信正常。未取得同一时刻的双源逐笔原始记录，未完成线上方向交叉验证。
