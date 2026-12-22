# Scheme A Encrypted Docker Deployment (`voice-screen`)

Serverside runs ONLY a `garble`-obfuscated static Go collector binary inside a `FROM scratch` zero-shell Docker container backed by a LUKS2 encrypted data volume (`dm-crypt` AES-NI). Python ML/LLM strategy, models, and prompts remain exclusively on your local Mac.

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
