# Scheme A Encrypted Docker Deployment (`voice-screen`)

Serverside runs ONLY a `garble`-obfuscated static Go collector binary inside a `FROM scratch` zero-shell Docker container backed by a LUKS2 encrypted data volume (`dm-crypt` AES-NI). Python ML/LLM strategy, models, and prompts remain exclusively on your local Mac.

## Security Properties
- **No source code on server**: Binary is cross-compiled locally (`garble -literals -tiny`) and packed into `FROM scratch` (no `/bin/sh`, no `.go`/`.py` files).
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
