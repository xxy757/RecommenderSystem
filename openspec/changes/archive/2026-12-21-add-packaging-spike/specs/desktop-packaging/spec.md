## Purpose

StockAdvisor 将以 Mac 桌面 app 形式在内部小范围分发，Python 后端以独立可执行的后台进程随 app 一起运行。本能力约定该后台进程打包产物必须满足的条件，以及用于证明产物可用的自检行为，使用户无需安装 Python 即可运行。

## ADDED Requirements

### Requirement: 后台进程自检

打包后的后台进程 SHALL 提供自检命令，依次执行依赖导入、模型训练与预测、JS 引擎、本机 HTTP 服务健康检查、一次真实涨停池拉取共 5 项检查，并在标准输出最后一行输出单行 JSON 报告。所有检查都 MUST 执行，单项失败 MUST NOT 中断其余检查，且 MUST NOT 自动重试。对应 [design.md](../../design.md) 业务流程图 `B_SELFTEST` → `B_CHECKS`。

#### Scenario: 自检全部通过

- **WHEN** 在不依赖本机 Python 环境的条件下运行自检，且网络可访问行情接口
- **THEN** 进程以退出码 0 结束，报告 `ok` 为 true，5 项检查状态均为 `pass`

#### Scenario: 单项失败

- **WHEN** 任意一项检查失败（例如无法访问行情接口）
- **THEN** 其余检查照常执行；该项状态为 `fail` 并附错误说明；报告 `ok` 为 false；进程以退出码 1 结束

#### Scenario: 健康检查超时

- **WHEN** 本机 HTTP 服务在 5 秒内没有对健康检查请求返回 200
- **THEN** `http_health` 状态为 `fail`

### Requirement: 自检数据隔离

自检 SHALL 使用新建的临时数据库，MUST NOT 读写用户已有的数据库文件。对应数据流图 `D_TMP`。

#### Scenario: 自检后用户数据不变

- **WHEN** 在已有数据库的环境中运行自检
- **THEN** 已有数据库文件内容与修改时间不变，报告中的数据库路径位于临时目录

### Requirement: 打包产物约束

后台进程打包产物 SHALL 满足：目录总大小不超过 250MB；内部所有动态库与可执行文件只依赖产物自身或 macOS 系统库；不包含 `.env` 文件或任何 DeepSeek key。对应业务流程图 `B_INSPECT`。

#### Scenario: 产物检查通过

- **WHEN** 对构建产物运行产物检查
- **THEN** 体积、动态库路径、敏感文件三项均无违规，检查以退出码 0 结束

#### Scenario: 引用了本机第三方库

- **WHEN** 产物内某个动态库依赖 Homebrew、`/usr/local` 或虚拟环境下的路径
- **THEN** 产物检查报告 `dylib_path` 违规并以退出码 1 结束
