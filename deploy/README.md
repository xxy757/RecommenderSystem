# Scheme A Encrypted Docker Deployment (`voice-screen`)

The live hub runs a `garble`-obfuscated static Go collector binary inside a `FROM scratch` zero-shell Docker container backed by a LUKS2 encrypted data volume (`dm-crypt` AES-NI). Python ML/LLM strategy, models, and prompts remain exclusively on your local Mac.

## Security Properties
- **No source code on server**: Binary is cross-compiled locally (`garble -literals`) and packed into `FROM scratch` (no `/bin/sh`, no `.go`/`.py` files).
- **Encrypted storage at rest**: SQLite DB (`db/state.db`), WAL hot backups (`backups/`), structured rotating JSON logs (`logs/hub.log`), and runtime config (`config/runtime.cfg`) live strictly inside LUKS2 `/var/lib/svc-store/vault.img`.
- **Fail-closed on reboot**: Container requires `-config-file /data/config/runtime.cfg`. If the server reboots before you unlock the LUKS vault, the container exits immediately without writing to unencrypted disk.
- **Zero `docker inspect` / `docker logs` leaks**: Secrets are loaded from `/data/config/runtime.cfg` inside Go (zero Docker `Env` secrets); `logging: driver: "none"` keeps `docker logs` empty while full operational JSON logs rotate inside `/data/logs/hub.log`.
- **Zero public port exposure**: Container binds strictly to `127.0.0.1:18080`. Connect from Mac via `./deploy/tunnel-mac.sh`.

## Daily Operations (from Mac)
- `./deploy/build-and-deploy.sh` — Rebuild obfuscated binary & update `svc-hub:latest`
- `./deploy/vault.sh status` — Check vault mount, container health, zero-leak checks
- `./deploy/vault.sh logs 100` — Inspect latest 100 structured JSON log lines from encrypted vault
- `./deploy/vault.sh unlock` — Unlock LUKS vault after server reboot and start container
- `./deploy/vault.sh lock` — Gracefully stop container (WAL checkpoint) and lock LUKS vault
- `./deploy/tunnel-mac.sh` — Forward `127.0.0.1:8080` to remote loopback for Tauri client (foreground)
- `./deploy/tunnel-launchd.sh install|status|restart|uninstall` — Install/manage macOS LaunchAgent auto-reconnecting SSH tunnel across sleep/wake & reboot
- `./deploy/sync-to-mac.sh` — Pull consistent SQLite backup + logs to Mac for local `run_pipeline.py --from-hub`
- `./deploy/sync-results-to-hub.sh` — After a successful local pipeline run, publish the display columns of recommendations, model_predictions, track_results and backtest_daily. Reopen the recommendation page to reload. The server-side worker stays disabled.

## v0.4.1 同步和故障排查

在 Mac 项目根目录执行。默认读取本机 `data/stock_advisor.db`。四表使用同一只读快照，任何一张为空时停止。SSH 将压缩结果送入远端宿主机 Python 3 的 SQLite 导入进程。加密卷必须已挂载。同步前备份到卷内 `backups/pre-sync-*.db`，同一事务替换四张展示表。请勿把远端展示库用作本机训练库。

仅在首次补历史时附加 `--seed-history /path/to/market.duckdb`。先用项目历史流程验证最近 25 个交易日的 bars、actions 和 signals 覆盖。导入按日期和代码补缺，保留已有盘中信号，不生成盘后完成快照。完成后执行 `./deploy/vault.sh restart` 重新加载焦点池。日常只同步结果无需重启。

发生异常退出时检查加密卷 `logs/crash.log`，已恢复的调度异常查 `logs/hub.log`。构建保留 garble 混淆，移除了会抑制运行时堆栈的 `-tiny`。堆栈中的名称和位置仍经过混淆。


## 服务器历史基础库

服务器加密卷内的 `db/history/market.duckdb` 保存历史基础表，`db/state.db` 继续提供实时 API。历史原始 JSON 在 `source_files`，同花顺三池在 `pools`，天梯在 `observations`，按来源时间选快照。旧 Mac SQLite 基础表另存 `legacy_market`，不得与同花顺池直接相加。旧本地文件仅供核对。研究层派生表继续在本机计算。

收盘文件发布后，在 Mac 执行 `.venv/bin/python history_source.py --end 2026-12-22`，日期替换成目标交易日。命令使用 SSH，服务器读取加密卷配置并执行增量，未新增定时任务。原下载命令的 --revision 和 --interval 不再适用。在线 focus_archive.py --bootstrap 只用于服务器业务库初始化。最近十日文件必须覆盖历史库最后一天，断档时停止。补采事务涵盖日线、复权、三池、龙虎榜和天梯，板块成分与竞价仍为原观测快照。历史库不随 state.db 的备份命令自动备份。

更新服务器历史采集代码使用 `./deploy/install-server-history.sh`。宿主机在加密卷 db/history/runtime 使用 Python 3.12、DuckDB 2.0.1 和 requests。安装脚本只分发基础采集与导入函数。首次迁移用服务器 incoming 目录接收历史原文件和 legacy.ndjson，在 db/history 下执行 `runtime/bin/python server_history.py --seed --end 2026-12-18`，已有库拒绝覆盖。

## 同花顺扩展归档

[范围及实测](../openspec/changes/archive-hithink-data/verification.md) · [接口清单](../docs/research/2026-12-26-hithink/endpoints.md)

运行 `deploy/install-server-history.sh` 安装历史主表与扩展采集脚本。先用已有的 history_source.py 更新主表，扩展采集以 bars 最新日期查询历史专题，当前快照则使用服务器实际采集时间。以下是手动入口，首次运行填入本次采集批次日期；续采同一批次时保持日期。扩展脚本不自动更新 Mac 页面。

```sh
ssh voice-screen 'cd /mnt/svc-vault/db/history && flock -n update.lock runtime/bin/python server_archive.py --batch 2026-12-26 --steps core details valuations briefings linked --budget 1000'
```

历史扩展步骤依次可选 `market`（指数、三表与成分）、`all-days`（可用竞价日期、分榜及日统计）、`stock`（按股查公告、新闻首屏和指标）、`seats`（席位）、`topics`（专题）、`news`（快讯、公告与新闻深翻）、`older-reports`（更早财报）。每个阶段按请求键跳过同批成功结果。预算只计新增请求；用完或剩余空间不足 4 GiB、认证失败或日限时以退出码 2 停止。检查 stats 中的未就绪、截断、缺页及失败，即使命令正常退出也不能认定全量完整。原始数据在 source_files，extra/ 为成功响应，errors/ 为错误元数据，pending/ 保留重新请求前的未就绪响应。不要在同一批次混合不同日期的即时快照。

2026-12-26 的一次性补采可只读查看进度。后台写入期间，历史库可能被锁定，Go 行情服务仍使用独立 SQLite。未建立系统定时器。

```sh
ssh voice-screen 'systemctl is-active stock-hithink-backfill-1226; tail -5 /mnt/svc-vault/db/history/backfill-20261226.log; df -h /mnt/svc-vault'
```

## 交易日竞价与盘后更新

[功能与验收](../openspec/changes/publish-hithink-insights/verification.md)。先在加密卷完成历史环境安装，再执行 `deploy/install-insights.sh`。Hub 的 HUB_INSIGHTS_DIR 为 /data/db/insights。Go 在交易时段写入 inbox，stock-insights.path 仅监听目录，stock-insights.service 通过 setpriv 以 65532 运行历史更新，每次完成即退出。原始数据保存在 market.duckdb，按日展示文件位于加密卷 db/insights。服务端无需 Mac 在线。

```sh
ssh voice-screen 'systemctl is-active stock-insights.path; systemctl show stock-insights.service -p Result,ExecMainStatus; tail -12 /mnt/svc-vault/logs/insights.log; df -h /mnt/svc-vault'
```

正常空闲时 path 为 active，service 为 inactive。若日志显示 history busy，检查历史补采进度与下一个调度时间。不要并发强行打开历史库。19:00、21:30 为最后两次当日复查。全量历史首次引导的 --seed 以本次已核验的 12/26 原始批次为依据，仅供首次部署，不用于日常更新。
