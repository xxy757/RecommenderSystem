#!/usr/bin/env bash
set -euo pipefail

# Open an encrypted SSH loopback tunnel so local macOS Tauri client connects to http://127.0.0.1:8080
REMOTE_HOST="${DEPLOY_HOST:-voice-screen}"
LOCAL_PORT="${LOCAL_PORT:-8080}"
REMOTE_PORT="${REMOTE_PORT:-18080}"

echo "Opening encrypted SSH tunnel: 127.0.0.1:${LOCAL_PORT} -> ${REMOTE_HOST}:127.0.0.1:${REMOTE_PORT}"
echo "Press Ctrl+C to close tunnel."
exec ssh -N \
  -o ServerAliveInterval=30 \
  -o ServerAliveCountMax=3 \
  -o ExitOnForwardFailure=yes \
  -L "127.0.0.1:${LOCAL_PORT}:127.0.0.1:${REMOTE_PORT}" \
  "$REMOTE_HOST"
