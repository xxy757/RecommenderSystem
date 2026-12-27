#!/usr/bin/env bash
set -euo pipefail

# Manage the LUKS2 encrypted data vault and svc-hub container on voice-screen.
# Passphrase and API keys live ONLY on your Mac at ~/.config/stockadvisor/voice-screen.env (chmod 600)
# and are piped strictly over SSH stdin — never written to unencrypted remote disk or docker inspect.

REMOTE_HOST="${DEPLOY_HOST:-voice-screen}"
LOCAL_SECRETS="${DEPLOY_SECRETS:-$HOME/.config/stockadvisor/voice-screen.env}"
VAULT_IMG="/var/lib/svc-store/vault.img"
VAULT_MAPPER="svc_vault"
VAULT_MNT="/mnt/svc-vault"
VAULT_SIZE_GB="${VAULT_SIZE_GB:-12}"

usage() {
  echo "Usage: $0 {init|unlock|lock|restart|status|logs [N]|smoke}" >&2
  exit 1
}

load_secrets() {
  if [[ ! -f "$LOCAL_SECRETS" ]]; then
    echo "ERROR: Local secrets file not found: $LOCAL_SECRETS" >&2
    exit 1
  fi
  # shellcheck disable=SC1090
  source "$LOCAL_SECRETS"
  : "${LUKS_PASSPHRASE:?LUKS_PASSPHRASE missing in $LOCAL_SECRETS}"
  : "${HUB_API_TOKEN:?HUB_API_TOKEN missing in $LOCAL_SECRETS}"
}

build_runtime_cfg() {
  cat <<EOF
HUB_LISTEN_ADDR=0.0.0.0:8080
HUB_API_TOKEN=${HUB_API_TOKEN}
HUB_ALLOWED_ORIGINS=${HUB_ALLOWED_ORIGINS:-tauri://localhost,http://localhost:1420,http://127.0.0.1:1420}
HUB_DB_PATH=/data/db/state.db
HUB_INSIGHTS_DIR=/data/db/insights
HUB_ENABLE_SCHEDULER=true
HUB_ENABLE_WORKER=false
HUB_LOG_FILE=/data/logs/hub.log
HUB_LOG_QUIET_STDOUT=true
HUB_BACKUP_DIR=/data/backups
HUB_BACKUP_KEEP_DAYS=14
HUB_L1_INTERVAL_SEC=${HUB_L1_INTERVAL_SEC:-6}
HUB_L2_INTERVAL_SEC=${HUB_L2_INTERVAL_SEC:-30}
HUB_L3_INTERVAL_SEC=${HUB_L3_INTERVAL_SEC:-2}
HUB_LARGE_ORDER_YUAN=${HUB_LARGE_ORDER_YUAN:-500000}
HUB_FOCUS_DAYS=${HUB_FOCUS_DAYS:-10}
HUB_SHORT_DAYS=${HUB_SHORT_DAYS:-5}
HUB_SHORT_GAIN_PCT=${HUB_SHORT_GAIN_PCT:-20}
HUB_LONG_DAYS=${HUB_LONG_DAYS:-10}
HUB_LONG_GAIN_PCT=${HUB_LONG_GAIN_PCT:-30}
HUB_EM_MIN_INTERVAL_MS=${HUB_EM_MIN_INTERVAL_MS:-800}
HUB_SENTIMENT_VERSION=${HUB_SENTIMENT_VERSION:-market.sentiment.v2}
HUB_SENTIMENT_ST_SCOPE=${HUB_SENTIMENT_ST_SCOPE:-include_st}
HITHINK_API_KEY=${HITHINK_API_KEY:-}
EOF
}

write_remote_config() {
  build_runtime_cfg | ssh "$REMOTE_HOST" "
set -euo pipefail
mountpoint -q '$VAULT_MNT'
mkdir -p '$VAULT_MNT/db' '$VAULT_MNT/logs' '$VAULT_MNT/backups' '$VAULT_MNT/config'
cat > '$VAULT_MNT/config/runtime.cfg'
chown 65532:65532 '$VAULT_MNT'
chown -R 65532:65532 '$VAULT_MNT/db' '$VAULT_MNT/logs' '$VAULT_MNT/backups' '$VAULT_MNT/config'
chmod 700 '$VAULT_MNT' '$VAULT_MNT/db' '$VAULT_MNT/logs' '$VAULT_MNT/backups' '$VAULT_MNT/config'
chmod 600 '$VAULT_MNT/config/runtime.cfg'
if command -v chcon >/dev/null 2>&1; then
  chcon -Rt container_file_t '$VAULT_MNT' 2>/dev/null || true
fi
"
}

cmd="${1:-}"
case "$cmd" in
  init)
    load_secrets
    echo "==> Initializing ${VAULT_SIZE_GB}GB LUKS2 vault at $REMOTE_HOST:$VAULT_IMG ..."
    printf '%s' "$LUKS_PASSPHRASE" | ssh "$REMOTE_HOST" "
set -euo pipefail
if [[ -f '$VAULT_IMG' ]]; then
  echo 'ERROR: vault image already exists at $VAULT_IMG; refusing to overwrite.' >&2
  exit 1
fi
mkdir -p /var/lib/svc-store '$VAULT_MNT'
chmod 700 /var/lib/svc-store '$VAULT_MNT'
truncate -s ${VAULT_SIZE_GB}G '$VAULT_IMG'
chmod 600 '$VAULT_IMG'
PASS=\$(cat)
printf '%s' \"\$PASS\" | cryptsetup luksFormat --type luks2 --cipher aes-xts-plain64 --key-size 512 --hash sha256 --batch-mode --key-file - '$VAULT_IMG'
printf '%s' \"\$PASS\" | cryptsetup open --key-file - '$VAULT_IMG' '$VAULT_MAPPER'
unset PASS
mkfs.ext4 -q -m 1 '/dev/mapper/$VAULT_MAPPER'
mount '/dev/mapper/$VAULT_MAPPER' '$VAULT_MNT'
chmod 700 '$VAULT_MNT'
"
    write_remote_config
    echo "==> LUKS2 vault initialized, mounted, and runtime.cfg stored strictly inside encrypted volume."
    ;;

  unlock)
    load_secrets
    echo "==> Unlocking LUKS2 vault and starting svc-hub on $REMOTE_HOST..."
    printf '%s' "$LUKS_PASSPHRASE" | ssh "$REMOTE_HOST" "
set -euo pipefail
mkdir -p '$VAULT_MNT'
chmod 700 '$VAULT_MNT'
if [[ ! -e '/dev/mapper/$VAULT_MAPPER' ]]; then
  cryptsetup open --key-file - '$VAULT_IMG' '$VAULT_MAPPER'
else
  cat >/dev/null
fi
if ! mountpoint -q '$VAULT_MNT'; then
  mount '/dev/mapper/$VAULT_MAPPER' '$VAULT_MNT'
  chmod 700 '$VAULT_MNT'
fi
"
    write_remote_config
    ssh "$REMOTE_HOST" 'cd /opt/svc-hub && docker compose up -d --force-recreate'
    ssh "$REMOTE_HOST" 'if test -f /etc/systemd/system/stock-insights.path; then systemctl restart stock-insights.path; fi'
    echo "==> svc-hub started."
    ;;

  restart)
    load_secrets
    write_remote_config
    ssh "$REMOTE_HOST" 'cd /opt/svc-hub && docker compose up -d --force-recreate'
    echo "==> svc-hub restarted with updated encrypted config."
    ;;

  lock)
    echo "==> Gracefully stopping svc-hub, unmounting, and locking LUKS2 vault..."
    ssh "$REMOTE_HOST" "
set -euo pipefail
if [[ -f /opt/svc-hub/docker-compose.yml ]]; then
  (cd /opt/svc-hub && docker compose down --timeout 15) || true
fi
if test -f /etc/systemd/system/stock-insights.path; then
  systemctl stop stock-insights.path
fi
if mountpoint -q '$VAULT_MNT'; then
  sync
  umount '$VAULT_MNT'
fi
if [[ -e '/dev/mapper/$VAULT_MAPPER' ]]; then
  cryptsetup close '$VAULT_MAPPER'
fi
echo 'Vault locked and closed.'
"
    ;;

  smoke)
    echo "==> Running one-shot live connectivity smoke test inside svc-hub:latest on $REMOTE_HOST..."
    ssh "$REMOTE_HOST" "docker run --rm --read-only --cap-drop=ALL --security-opt=no-new-privileges:true svc-hub:latest -smoke"
    ;;

  logs)
    lines="${2:-50}"
    ssh "$REMOTE_HOST" "mountpoint -q '$VAULT_MNT' && tail -n '$lines' '$VAULT_MNT/logs/hub.log' || echo 'Vault not mounted or log missing'"
    ;;

  status)
    load_secrets
    ssh "$REMOTE_HOST" "
echo '=== VAULT MOUNT ==='
mountpoint '$VAULT_MNT' && df -h '$VAULT_MNT' || echo 'LOCKED / NOT MOUNTED'
echo '=== CONTAINER ==='
docker ps -a --filter name=svc-hub --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
docker stats --no-stream --format 'CPU={{.CPUPerc}} MEM={{.MemUsage}}' svc-hub 2>/dev/null || true
echo '=== DOCKER LOGS BYTE COUNT (expect 0) ==='
docker logs svc-hub 2>&1 | wc -c
echo '=== DOCKER INSPECT ENV (expect no secrets) ==='
docker inspect --format '{{json .Config.Env}}' svc-hub 2>/dev/null || true
echo '=== LISTENING PORT CHECK ==='
ss -tulnp | grep 18080 || true
echo '=== ENCRYPTED LOG & DB FILES ==='
ls -lh '$VAULT_MNT/db' '$VAULT_MNT/logs' '$VAULT_MNT/backups' 2>/dev/null || true
"
    echo "=== LOOPBACK /health ==="
    ssh "$REMOTE_HOST" "curl -sS -m 5 http://127.0.0.1:18080/health"
    echo ""
    ;;

  *)
    usage
    ;;
esac
