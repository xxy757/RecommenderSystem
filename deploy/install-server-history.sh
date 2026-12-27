#!/usr/bin/env bash
# Install only the history collector and base table readers. No model or strategy code.
set -euo pipefail
cd "$(dirname "$0")/.."
host=${DEPLOY_HOST:-voice-screen}
root=/mnt/svc-vault/db/history
ssh "$host" "mountpoint -q /mnt/svc-vault && cd $root && runtime/bin/python -c 'import duckdb,requests'"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
cp server_history.py server_archive.py "$stage/"
sed '/^def bars(/,/^def get_json(/{ /^def get_json(/!d; }
     /^DEFAULT_HOLD_DAYS/,$d' history_build.py >"$stage/history_build.py"
sed '/^if __name__ ==/,$d' history_source.py >"$stage/history_source.py"
(cd "$stage" && PYTHONDONTWRITEBYTECODE=1 "$OLDPWD/.venv/bin/python" -c 'import server_history,server_archive')
scp -q "$stage"/*.py "$host:$root/"
ssh "$host" "cd $root && runtime/bin/python -c 'import server_history,server_archive'"
