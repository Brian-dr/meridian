#!/usr/bin/env bash
# Install or upgrade Meridian as a systemd service.
#
# Fresh install (run as your normal user, with sudo available):
#   sudo bash deploy/install.sh
#   sudo MERIDIAN_HOST=100.64.0.10 MERIDIAN_PORT=8799 bash deploy/install.sh
#
# The installer never overwrites config/sites.json, config/host_metrics.json,
# data/ or /etc/meridian.env. Configure the admin password in
# /etc/meridian.env (or pass MERIDIAN_ADMIN_PASSWORD on a fresh install).
set -euo pipefail

SOURCE_DIR="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
DEST_DIR="${MERIDIAN_INSTALL_DIR:-/opt/meridian}"
SERVICE_NAME="${MERIDIAN_SERVICE_NAME:-meridian.service}"
HOST="${MERIDIAN_HOST:-127.0.0.1}"
PORT="${MERIDIAN_PORT:-8799}"
DATA_DIR="${MERIDIAN_DATA_DIR:-$DEST_DIR/data}"

RUN_AS="${MERIDIAN_SERVICE_USER:-${SUDO_USER:-$(id -un)}}"
RUN_GROUP="${MERIDIAN_SERVICE_GROUP:-$(id -gn "$RUN_AS" 2>/dev/null || true)}"
PYTHON_BIN="${MERIDIAN_PYTHON:-$(command -v python3 || true)}"
ENV_FILE="/etc/meridian.env"

if [[ "$(id -u)" -eq 0 ]]; then
  SUDO=""
elif command -v sudo >/dev/null 2>&1; then
  SUDO="sudo"
else
  echo "Run as a user with sudo, or as root." >&2
  exit 2
fi

if [[ -z "$RUN_AS" || "$RUN_AS" == "root" ]]; then
  echo "Refusing to run the service as root. Set MERIDIAN_SERVICE_USER to a non-root account." >&2
  exit 2
fi
if ! id "$RUN_AS" >/dev/null 2>&1; then
  echo "Service user does not exist: $RUN_AS" >&2
  exit 2
fi
if [[ -z "$RUN_GROUP" ]]; then
  echo "Service group could not be resolved for $RUN_AS" >&2
  exit 2
fi
if [[ -z "$PYTHON_BIN" || ! -x "$PYTHON_BIN" ]]; then
  echo "python3 was not found. Set MERIDIAN_PYTHON to its absolute path." >&2
  exit 2
fi
if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)'; then
  echo "Meridian needs Python 3.9 or newer (found $("$PYTHON_BIN" --version 2>&1))." >&2
  exit 2
fi

for file in app.py collector.py host_metrics.py registry.py auth.py \
  static/index.html static/manage.js config/sites.example.json \
  config/host_metrics.example.json deploy/meridian.service.in; do
  if [[ ! -f "$SOURCE_DIR/$file" ]]; then
    echo "Missing source file: $SOURCE_DIR/$file" >&2
    exit 2
  fi
done

echo "Installing Meridian to ${DEST_DIR}..."
$SUDO install -d -o "$RUN_AS" -g "$RUN_GROUP" -m 755 "$DEST_DIR"
$SUDO install -d -o "$RUN_AS" -g "$RUN_GROUP" -m 750 "$DATA_DIR"
$SUDO install -d -o "$RUN_AS" -g "$RUN_GROUP" -m 755 "$DEST_DIR/static" "$DEST_DIR/config"

$SUDO install -o "$RUN_AS" -g "$RUN_GROUP" -m 644 \
  "$SOURCE_DIR/app.py" "$SOURCE_DIR/collector.py" "$SOURCE_DIR/host_metrics.py" \
  "$SOURCE_DIR/registry.py" "$SOURCE_DIR/auth.py" "$DEST_DIR/"
$SUDO cp -a "$SOURCE_DIR/static/." "$DEST_DIR/static/"
$SUDO chown -R "$RUN_AS:$RUN_GROUP" "$DEST_DIR/static"

# Only examples are copied here. Existing real configs (and all data) are
# intentionally preserved, so upgrades never overwrite local knowledge.
$SUDO install -o "$RUN_AS" -g "$RUN_GROUP" -m 644 \
  "$SOURCE_DIR/config/sites.example.json" \
  "$SOURCE_DIR/config/host_metrics.example.json" "$DEST_DIR/config/"
if [[ -f "$SOURCE_DIR/config/README.md" ]]; then
  $SUDO install -o "$RUN_AS" -g "$RUN_GROUP" -m 644 \
    "$SOURCE_DIR/config/README.md" "$DEST_DIR/config/README.md"
fi
if [[ -f "$SOURCE_DIR/README.md" ]]; then
  $SUDO install -o "$RUN_AS" -g "$RUN_GROUP" -m 644 "$SOURCE_DIR/README.md" "$DEST_DIR/README.md"
fi
if [[ -d "$SOURCE_DIR/docs" ]]; then
  $SUDO install -d -o "$RUN_AS" -g "$RUN_GROUP" -m 755 "$DEST_DIR/docs"
  $SUDO cp -a "$SOURCE_DIR/docs/." "$DEST_DIR/docs/"
  $SUDO chown -R "$RUN_AS:$RUN_GROUP" "$DEST_DIR/docs"
fi

if [[ -n "${MERIDIAN_ADMIN_PASSWORD:-}" && ! -f "$ENV_FILE" ]]; then
  # /etc/meridian.env is loaded by systemd before the service starts.
  umask 077
  TEMP_ENV="$(mktemp)"
  printf 'MERIDIAN_ADMIN_PASSWORD=%s\n' "$MERIDIAN_ADMIN_PASSWORD" > "$TEMP_ENV"
  $SUDO install -o root -g root -m 600 "$TEMP_ENV" "$ENV_FILE"
  rm -f "$TEMP_ENV"
  echo "Wrote admin password environment file: $ENV_FILE"
fi

UNIT_TMP="$(mktemp)"
trap 'rm -f "$UNIT_TMP"' EXIT
"$PYTHON_BIN" - "$SOURCE_DIR/deploy/meridian.service.in" "$UNIT_TMP" \
  "$DEST_DIR" "$RUN_AS" "$RUN_GROUP" "$HOST" "$PORT" "$DATA_DIR" "$PYTHON_BIN" <<'PY'
import sys
from pathlib import Path

template, output, install_dir, user, group, host, port, data_dir, python_bin = sys.argv[1:]
text = Path(template).read_text(encoding="utf-8")
for token, value in {
    "@INSTALL_DIR@": install_dir,
    "@SERVICE_USER@": user,
    "@SERVICE_GROUP@": group,
    "@HOST@": host,
    "@PORT@": port,
    "@DATA_DIR@": data_dir,
    "@PYTHON@": python_bin,
}.items():
    text = text.replace(token, value)
Path(output).write_text(text, encoding="utf-8")
PY

$SUDO install -o root -g root -m 644 "$UNIT_TMP" "/etc/systemd/system/$SERVICE_NAME"
$SUDO systemctl daemon-reload
$SUDO systemctl enable "$SERVICE_NAME" >/dev/null
$SUDO systemctl restart "$SERVICE_NAME"

HEALTH_HOST="$HOST"
if [[ "$HOST" == "0.0.0.0" || "$HOST" == "::" ]]; then
  HEALTH_HOST="127.0.0.1"
fi
for _ in $(seq 1 25); do
  if curl --max-time 3 -fsS "http://${HEALTH_HOST}:${PORT}/api/health" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

$SUDO systemctl --no-pager --full status "$SERVICE_NAME" | sed -n '1,16p'
curl --max-time 8 -fsS "http://${HEALTH_HOST}:${PORT}/api/health"
printf '\nMeridian is available at http://%s:%s/\n' "$HOST" "$PORT"
if [[ ! -f "$ENV_FILE" ]]; then
  echo "Admin console is disabled until you set MERIDIAN_ADMIN_PASSWORD in $ENV_FILE and restart the service." >&2
fi
