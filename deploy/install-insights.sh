#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
host=${DEPLOY_HOST:-voice-screen}
ssh "$host" 'set -e
mountpoint -q /mnt/svc-vault
cd /mnt/svc-vault/db/history
test -f market.duckdb
install -d -m700 -o65532 -g65532 ../insights ../insights/inbox
chown 65532:65532 . market.duckdb update.lock
if command -v setfacl >/dev/null; then setfacl -R -m u:65532:rX runtime; else chgrp -R 65532 runtime; chmod -R g+rX runtime; fi'
scp -q server_insights.py "$host:/mnt/svc-vault/db/history/"
scp -q deploy/stock-insights.{path,service} "$host:/etc/systemd/system/"
ssh "$host" 'set -e
cd /mnt/svc-vault/db/history
setpriv --reuid=65532 --regid=65532 --clear-groups runtime/bin/python -B -c "import server_insights"
systemd-analyze verify /etc/systemd/system/stock-insights.{path,service}
systemctl daemon-reload
systemctl reset-failed stock-insights.path stock-insights.service 2>/dev/null || true
systemctl enable --now stock-insights.path
systemctl is-active stock-insights.path'
