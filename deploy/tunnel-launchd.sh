#!/usr/bin/env bash
set -euo pipefail

# Manage a macOS LaunchAgent that keeps the encrypted SSH loopback tunnel alive
# across sleep/wake, Wi-Fi changes, and reboots.
# Usage: ./deploy/tunnel-launchd.sh {install|uninstall|status|restart}

LABEL="com.stockadvisor.ssh-tunnel"
PLIST_PATH="$HOME/Library/LaunchAgents/${LABEL}.plist"
LOG_DIR="$HOME/Library/Logs"
OUT_LOG="${LOG_DIR}/stockadvisor-ssh-tunnel.log"
ERR_LOG="${LOG_DIR}/stockadvisor-ssh-tunnel.err.log"
UID_NUM="$(id -u)"

REMOTE_HOST="${DEPLOY_HOST:-voice-screen}"
LOCAL_PORT="${LOCAL_PORT:-8080}"
REMOTE_PORT="${REMOTE_PORT:-18080}"

usage() {
  echo "Usage: $0 {install|uninstall|status|restart}" >&2
  exit 1
}

stop_legacy_manual_tunnel() {
  local ctl="/tmp/stockadvisor-tunnel-${LOCAL_PORT}.ctl"
  if [[ -S "$ctl" ]]; then
    ssh -S "$ctl" -O exit "$REMOTE_HOST" >/dev/null 2>&1 || true
    rm -f "$ctl"
  fi
}

write_plist() {
  mkdir -p "$(dirname "$PLIST_PATH")" "$LOG_DIR"
  cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/ssh</string>
    <string>-N</string>
    <string>-T</string>
    <string>-o</string>
    <string>BatchMode=yes</string>
    <string>-o</string>
    <string>ExitOnForwardFailure=yes</string>
    <string>-o</string>
    <string>ServerAliveInterval=15</string>
    <string>-o</string>
    <string>ServerAliveCountMax=3</string>
    <string>-o</string>
    <string>TCPKeepAlive=yes</string>
    <string>-o</string>
    <string>ConnectTimeout=10</string>
    <string>-o</string>
    <string>ControlMaster=no</string>
    <string>-o</string>
    <string>ControlPath=none</string>
    <string>-L</string>
    <string>127.0.0.1:${LOCAL_PORT}:127.0.0.1:${REMOTE_PORT}</string>
    <string>${REMOTE_HOST}</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>5</integer>
  <key>ProcessType</key>
  <string>Background</string>
  <key>StandardOutPath</key>
  <string>${OUT_LOG}</string>
  <key>StandardErrorPath</key>
  <string>${ERR_LOG}</string>
</dict>
</plist>
EOF
  chmod 600 "$PLIST_PATH"
  plutil -lint "$PLIST_PATH" >/dev/null
}

bootout_if_loaded() {
  launchctl bootout "gui/${UID_NUM}/${LABEL}" >/dev/null 2>&1 || true
}

cmd="${1:-}"
case "$cmd" in
  install)
    stop_legacy_manual_tunnel
    bootout_if_loaded
    write_plist
    launchctl bootstrap "gui/${UID_NUM}" "$PLIST_PATH"
    launchctl kickstart -k "gui/${UID_NUM}/${LABEL}" >/dev/null 2>&1 || true
    echo "==> Installed & started LaunchAgent: ${LABEL}"
    echo "    Plist: ${PLIST_PATH}"
    echo "    Tunnel: 127.0.0.1:${LOCAL_PORT} -> ${REMOTE_HOST}:127.0.0.1:${REMOTE_PORT}"
    ;;

  restart)
    launchctl kickstart -k "gui/${UID_NUM}/${LABEL}"
    echo "==> Restarted LaunchAgent: ${LABEL}"
    ;;

  uninstall)
    bootout_if_loaded
    rm -f "$PLIST_PATH"
    echo "==> Uninstalled LaunchAgent: ${LABEL}"
    ;;

  status)
    echo "=== LAUNCHD JOB ==="
    launchctl print "gui/${UID_NUM}/${LABEL}" 2>&1 | grep -E 'state =|pid =|last exit code|runs =' || echo "(not loaded)"
    echo "=== LOCAL PORT ${LOCAL_PORT} ==="
    lsof -nP -iTCP:"${LOCAL_PORT}" -sTCP:LISTEN 2>&1 || echo "(not listening)"
    echo "=== /health CHECK ==="
    curl -fsS --max-time 5 "http://127.0.0.1:${LOCAL_PORT}/health" || echo "(unreachable)"
    echo ""
    ;;

  *)
    usage
    ;;
esac
