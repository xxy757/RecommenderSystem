#!/usr/bin/env bash
set -euo pipefail

# Build garble-obfuscated static linux/amd64 Go binary locally on Mac,
# stream ONLY the compiled binary + Dockerfile to remote host to build a FROM scratch image,
# then remove the remote temp dir immediately. ZERO source code ever touches the server.

REMOTE_HOST="${DEPLOY_HOST:-voice-screen}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
OUT_BIN="$SCRIPT_DIR/bin/svc-hub"
GARBLE_BIN="${GARBLE_BIN:-$(go env GOPATH)/bin/garble}"

mkdir -p "$SCRIPT_DIR/bin"

if [[ ! -x "$GARBLE_BIN" ]]; then
  echo "ERROR: garble not found at $GARBLE_BIN. Install with: go install mvdan.cc/garble@latest" >&2
  exit 1
fi

echo "==> [1/4] Cross-compiling garble-obfuscated linux/amd64 static binary..."
(
  cd "$REPO_ROOT/server-go"
  GOTOOLCHAIN="${GARBLE_GOTOOLCHAIN:-local}" GOOS=linux GOARCH=amd64 CGO_ENABLED=0 \
    "$GARBLE_BIN" -literals -tiny -seed=random \
    build -trimpath -ldflags="-s -w" -o "$OUT_BIN" ./cmd/server
)
chmod 755 "$OUT_BIN"
ls -lh "$OUT_BIN"

echo "==> [2/4] Auditing binary strings for leaked business identifiers..."
LEAKS="$(strings "$OUT_BIN" | grep -iE 'stockadvisor|limit_up|eastmoney|hithink|sentiment_score' | head -n 20 || true)"
if [[ -n "$LEAKS" ]]; then
  echo "INFO: residual protocol/JSON tag strings (expected only if reflected by encoding/json):"
  echo "$LEAKS" | head -n 10
else
  echo "OK: zero plaintext business strings found by strings(1)"
fi

echo "==> [3/4] Building FROM scratch image on $REMOTE_HOST (zero source files uploaded)..."
REMOTE_TMP="$(ssh "$REMOTE_HOST" 'mktemp -d /tmp/svc-build.XXXXXX')"
trap 'ssh "$REMOTE_HOST" "rm -rf $REMOTE_TMP" >/dev/null 2>&1 || true' EXIT

scp -q "$OUT_BIN" "$SCRIPT_DIR/Dockerfile" "$REMOTE_HOST:$REMOTE_TMP/"
ssh "$REMOTE_HOST" "
set -euo pipefail
cp /etc/pki/tls/certs/ca-bundle.crt '$REMOTE_TMP/ca-certificates.crt'
docker build --no-cache -t svc-hub:latest '$REMOTE_TMP'
rm -rf '$REMOTE_TMP'
mkdir -p /opt/svc-hub
chmod 700 /opt/svc-hub
"
scp -q "$SCRIPT_DIR/docker-compose.yml" "$REMOTE_HOST:/opt/svc-hub/docker-compose.yml"
ssh "$REMOTE_HOST" 'chmod 600 /opt/svc-hub/docker-compose.yml'

echo "==> [4/4] Image svc-hub:latest built and compose installed on $REMOTE_HOST."
ssh "$REMOTE_HOST" 'docker images svc-hub:latest --format "table {{.Repository}}\t{{.Tag}}\t{{.Size}}\t{{.CreatedAt}}"'
