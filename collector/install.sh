#!/bin/sh
# WatchDog collector installer. Run it on the server you want watched, as root (or with sudo):
#
#   curl -fsSL https://YOUR-WATCHDOG-API/collector/install.sh | sudo WD_API_URL=https://YOUR-WATCHDOG-API WD_TOKEN=wd_... WD_SITE_URL=https://your-site sh
#
# It downloads the collector from the WatchDog API, puts it in /opt/watchdog-collector, writes the settings to a private file
# (/etc/watchdog-collector.env, readable by root only) and starts it as a system service that survives reboots.
# Nothing else on the server is changed. Run it again to update, or with WD_UNINSTALL=1 to remove it.
#
# Optional settings (environment variables):
#   WD_DOCKER=1     also report the Docker containers labelled watchdog.monitor=true (adds the service user to the docker group)
#   WD_INTERVAL=30  seconds between samples
set -eu

DIR=/opt/watchdog-collector
ENV_FILE=/etc/watchdog-collector.env
UNIT=/etc/systemd/system/watchdog-collector.service
USER_NAME=watchdog

say() { printf '%s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run this as root: put sudo before sh at the end of the command."
command -v systemctl >/dev/null 2>&1 || die "this installer needs systemd. On another system, run the collector by hand (see the dashboard)."

if [ "${WD_UNINSTALL:-}" = "1" ]; then
  systemctl disable --now watchdog-collector 2>/dev/null || true
  rm -f "$UNIT" "$ENV_FILE"
  rm -rf "$DIR"
  systemctl daemon-reload
  id "$USER_NAME" >/dev/null 2>&1 && userdel "$USER_NAME" 2>/dev/null || true
  say "WatchDog collector removed."
  exit 0
fi

API="${WD_API_URL:-}"
TOKEN="${WD_TOKEN:-}"
SITE="${WD_SITE_URL:-}"
API="${API%/}"
[ -n "$API" ] || die "WD_API_URL is missing (copy the whole command from the WatchDog dashboard)."
case "$API" in http://*|https://*) ;; *) die "WD_API_URL must start with https://" ;; esac

# An update without a new token keeps the settings that are already there.
if [ -z "$TOKEN" ] && [ -f "$ENV_FILE" ]; then
  say "Updating the collector, keeping its current settings."
  KEEP=1
else
  KEEP=0
  [ -n "$TOKEN" ] || die "WD_TOKEN is missing (copy the whole command from the WatchDog dashboard)."
  [ -n "$SITE" ] || die "WD_SITE_URL is missing (copy the whole command from the WatchDog dashboard)."
  case "$SITE" in http://*|https://*) ;; *) die "WD_SITE_URL must start with https://" ;; esac
fi

command -v python3 >/dev/null 2>&1 || die "python3 is not installed. On Ubuntu/Debian: apt install -y python3 python3-venv"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || die "python3 is older than 3.9."
python3 -c 'import venv, ensurepip' 2>/dev/null || die "python3-venv is missing. On Ubuntu/Debian: apt install -y python3-venv"
command -v curl >/dev/null 2>&1 || die "curl is not installed."
command -v tar >/dev/null 2>&1 || die "tar is not installed."

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

say "1/4 Downloading the collector from $API ..."
curl -fsSL "$API/collector/bundle.tgz" -o "$TMP/bundle.tgz" || die "could not download the collector from $API (is the API address right and reachable?)."
mkdir -p "$TMP/src"
tar -xzf "$TMP/bundle.tgz" -C "$TMP/src"
[ -f "$TMP/src/collector/main.py" ] && [ -f "$TMP/src/requirements.txt" ] || die "the download is not a collector."

say "2/4 Installing into $DIR ..."
id "$USER_NAME" >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin "$USER_NAME"
mkdir -p "$DIR"
rm -rf "$DIR/collector"
cp -r "$TMP/src/collector" "$DIR/collector"
cp "$TMP/src/requirements.txt" "$DIR/requirements.txt"
[ -d "$DIR/venv" ] || python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install --quiet --disable-pip-version-check -r "$DIR/requirements.txt"
chown -R root:root "$DIR"

if [ "$KEEP" = "0" ]; then
  say "3/4 Writing the settings to $ENV_FILE (private) ..."
  umask 077
  {
    printf 'API_URL=%s\n' "$API"
    printf 'COLLECTOR_TOKEN=%s\n' "$TOKEN"
    printf 'SITE_URL=%s\n' "$SITE"
    printf 'COLLECT_INTERVAL_SEC=%s\n' "${WD_INTERVAL:-30}"
    # Docker is reported only when asked for, so a server without Docker (or without permission) stays quiet.
    if [ "${WD_DOCKER:-}" = "1" ]; then printf 'SERVICES_DOCKER=true\nLOGS_DOCKER=true\n'; else printf 'SERVICES_DOCKER=false\nLOGS_DOCKER=false\n'; fi
  } > "$ENV_FILE"
  chown root:root "$ENV_FILE"
  chmod 600 "$ENV_FILE"
else
  say "3/4 Keeping the settings in $ENV_FILE."
fi

GROUPS_LINE=""
if [ "${WD_DOCKER:-}" = "1" ] && getent group docker >/dev/null 2>&1; then
  GROUPS_LINE="SupplementaryGroups=docker"
fi

say "4/4 Starting the service ..."
cat > "$UNIT" <<EOF
[Unit]
Description=WatchDog collector
After=network-online.target
Wants=network-online.target

[Service]
User=$USER_NAME
$GROUPS_LINE
EnvironmentFile=$ENV_FILE
WorkingDirectory=$DIR
ExecStart=$DIR/venv/bin/python -m collector
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now watchdog-collector >/dev/null 2>&1
systemctl restart watchdog-collector
sleep 3

if systemctl is-active --quiet watchdog-collector; then
  say ""
  say "Done. The collector is running and will start again after a reboot."
  say "The site turns green in the WatchDog dashboard within a minute."
  say "Logs:      journalctl -u watchdog-collector -f"
  say "Remove it: curl -fsSL $API/collector/install.sh | sudo WD_API_URL=$API WD_UNINSTALL=1 sh"
else
  say ""
  say "The collector did not start. The last lines of its log:"
  journalctl -u watchdog-collector -n 15 --no-pager || true
  exit 1
fi
