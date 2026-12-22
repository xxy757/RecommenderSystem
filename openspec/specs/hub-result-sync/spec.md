# hub-result-sync Specification

## Purpose
在云端展示本机选股结果和焦点触发依据，保证并发断连时行情服务可用。见[设计](../../changes/archive/2026-12-22-publish-hub-results/design.md)。

## Requirements
### Requirement: 结果同步与安全展示
系统 SHALL 使用 SSH 将本机四张结果表的展示列原子同步至已挂载加密卷，补近期历史时保留已有行情。不得上传模型文件、策略或密钥。
#### Scenario: S1 B_CHECK 发布结果
- **WHEN** Mac 执行同步
- **THEN** 成功后可按日查推荐、预测、跟踪和双费率回测，来源为空或事务失败则保留原结果

### Requirement: 焦点显示与并发推送
系统 SHALL 按有效留池窗口独立展示各累涨条件，断开连接不得影响其他用户。
#### Scenario: S2 B_GAIN 累涨
- **WHEN** 交易日连续且复权累计达到配置的 5 日 20% 或 10 日 30% 门槛
- **THEN** 焦点列表和详情展示标签，可筛选并查看留池截止日，同时触板保留标签，缺日不触发该窗口
#### Scenario: S3 H 并发断连
- **WHEN** 行情正在广播且客户端断开
- **THEN** 服务继续运行并可重连
