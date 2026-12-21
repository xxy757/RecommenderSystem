#!/usr/bin/env bash
set -euo pipefail

# Pull consistent SQLite snapshot and encrypted operational logs from voice-screen back to Mac
# for local Python ML/LLM runs (run_pipeline.py --from-hub) and performance optimization.

REMOTE_HOST="${DEPLOY_HOST:-voice-screen}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
SYNC_DIR="${SYNC_DIR:-$REPO_ROOT/data/remote-sync}"
VAULT_MNT="/mnt/svc-vault"

mkdir -p "$SYNC_DIR/backups" "$SYNC_DIR/logs"

echo "==> Checking remote vault and syncing backups + operational logs..."
LATEST_BACKUP="$(ssh "$REMOTE_HOST" "mountpoint -q '$VAULT_MNT' && ls -1t '$VAULT_MNT'/backups/state-*.db 2>/dev/null | head -n 1" || true)"

if [[ -n "$LATEST_BACKUP" ]]; then
  echo "Pulling latest WAL-consistent backup: $LATEST_BACKUP"
  scp -q "$REMOTE_HOST:$LATEST_BACKUP" "$SYNC_DIR/backups/"
else
  echo "No daily backup yet; pulling consistent snapshot via sqlite3 online backup..."
  SNAP_NAME="state-live-$(date +%Y%m%d-%H%M%S).db"
  ssh "$REMOTE_HOST" "
set -euo pipefail
mountpoint -q '$VAULT_MNT'
TMP_SNAP='$VAULT_MNT/backups/$SNAP_NAME.tmp'
if command -v sqlite3 >/dev/null 2>&1; then
  sqlite3 '$VAULT_MNT/db/state.db' \".backup '\$TMP_SNAP'\"
else
  cp '$VAULT_MNT/db/state.db' \"\$TMP_SNAP\"
fi
mv \"\$TMP_SNAP\" '$VAULT_MNT/backups/$SNAP_NAME'
chmod 600 '$VAULT_MNT/backups/$SNAP_NAME'
"
  scp -q "$REMOTE_HOST:$VAULT_MNT/backups/$SNAP_NAME" "$SYNC_DIR/backups/"
  ssh "$REMOTE_HOST" "rm -f '$VAULT_MNT/backups/$SNAP_NAME'"
fi

scp -q "$REMOTE_HOST:$VAULT_MNT/logs/hub.log" "$SYNC_DIR/logs/hub.log" 2>/dev/null || true
ls -lh "$SYNC_DIR/backups" "$SYNC_DIR/logs"
echo "Done. You can run local Python pipeline against a synced DB with:"
echo "  SQLITE_PATH=$SYNC_DIR/backups/<state-file>.db .venv/bin/python run_pipeline.py --from-hub"
