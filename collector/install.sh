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
#   The collector has FULL CONTROL and runs as root: after you approve a request (in WhatsApp or the dashboard) it can restart,
#   stop or start any container or PM2 process, run any command, and change any file. Nothing runs without your approval.
#   WD_ACTIONS=0    monitor only: run no action at all (actions are on by default).
#   WD_LIBRARIES=0  do not read the website's lock files (by default the folders Docker Compose started the containers from, and the
#                   folders in WD_APP_PATHS=/a,/b, are searched for package-lock.json, requirements.txt, Pipfile.lock, poetry.lock and
#                   composer.lock, so WatchDog can say which library versions have known security problems; the service user gets read
#                   access to THOSE FILES ONLY, not to the rest of the folder, so a .env next to them stays private)
#   WD_RUNBOOKS=1   learn, once, how the app is deployed here (its Docker Compose projects, whether the folder is a git repository, who owns
#                   it) and write runbooks to redeploy the whole app, roll it back (to the version that was running before the last
#                   redeploy) and rebuild each service. They only run after you approve a request, and only as the owner of the
#                   project's folder. See collector/profile.py for exactly what is written. Run the command again to learn again.
#   WD_CODE=0      do not let the assistant read the website's code (on by default: list folders, read and search files inside the
#                   project folders; never .env files, keys or certificates; secrets in what it reads are hidden)
#   WD_LIVE=0      do not let the assistant ask this server live read-only questions (on by default: containers, one container's logs,
#                   stats, the web server's config, services, open ports, package files; named reads only, secrets hidden, nothing changed;
#                   the service also gets the systemd-journal group so it can read the system log)
#   WD_DOCKER=0     do not look at Docker (by default Docker is used when it is found on the server: every container is
#                   listed with its state and its error lines, and the service gets read access to the Docker socket)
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

# Missing pieces are installed by the script itself on Debian and Ubuntu (apt); elsewhere it says what to install.
APT_DONE=0
need_pkg() {  # need_pkg <apt package> <what is missing>
  if command -v apt-get >/dev/null 2>&1; then
    if [ "$APT_DONE" = "0" ]; then say "Installing what is missing ($2) ..."; apt-get update -qq >/dev/null 2>&1 || true; APT_DONE=1; fi
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$1" >/dev/null 2>&1 || die "could not install $1 with apt. Try: apt install -y $1"
  else
    die "$2 is missing. Please install the package $1 and run this command again."
  fi
}

command -v curl >/dev/null 2>&1 || need_pkg curl curl
command -v tar >/dev/null 2>&1 || need_pkg tar tar
command -v python3 >/dev/null 2>&1 || need_pkg python3 python3
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || die "python3 is older than 3.9."
python3 -c 'import venv, ensurepip' 2>/dev/null || need_pkg python3-venv "python3-venv"
# On some systems the version-specific package is the one that carries ensurepip.
python3 -c 'import venv, ensurepip' 2>/dev/null || need_pkg "python$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')-venv" "python venv"
python3 -c 'import venv, ensurepip' 2>/dev/null || die "python venv is still missing."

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

# ---- what is on this server (looked at on every run, so an update also picks up Docker or a web server installed later)
DOCKER_ON=0
if [ "${WD_DOCKER:-auto}" != "0" ]; then
  if [ "${WD_DOCKER:-}" = "1" ] || command -v docker >/dev/null 2>&1 || [ -S /var/run/docker.sock ]; then DOCKER_ON=1; fi
fi
GROUP_LIST=""
add_group() { getent group "$1" >/dev/null 2>&1 && GROUP_LIST="$GROUP_LIST $1"; return 0; }
if [ "$DOCKER_ON" = "1" ]; then
  SOCKET_GROUP="$(stat -c %G /var/run/docker.sock 2>/dev/null || true)"
  case "$SOCKET_GROUP" in ""|UNKNOWN|root) add_group docker ;; *) add_group "$SOCKET_GROUP" ;; esac
fi
CADDY_LOG=""; NGINX_ACCESS=""; NGINX_ERROR=""
[ -f /var/log/caddy/access.log ] && CADDY_LOG=/var/log/caddy/access.log
[ -f /var/log/nginx/access.log ] && NGINX_ACCESS=/var/log/nginx/access.log
[ -f /var/log/nginx/error.log ] && NGINX_ERROR=/var/log/nginx/error.log
# Caddy as a system service with no log file writes its access log to the journal: read it with journalctl (group systemd-journal).
CADDY_JOURNAL=0
if [ -z "$CADDY_LOG" ] && systemctl cat caddy >/dev/null 2>&1; then CADDY_JOURNAL=1; add_group systemd-journal; fi
# Nginx writes its logs for the adm group.
if [ -n "$NGINX_ACCESS" ] || [ -n "$NGINX_ERROR" ]; then add_group adm; fi
# Live reads (on unless WD_LIVE=0) read the system log too.
case " $GROUP_LIST " in *" systemd-journal "*) ;; *) [ "${WD_LIVE:-}" = "0" ] || add_group systemd-journal ;; esac

# ---- the website's own libraries: the lock files of the projects (read access to those files only)
# An update keeps the folders given earlier.
APP_PATHS="${WD_APP_PATHS:-$(sed -n 's/^APP_PATHS=//p' "$ENV_FILE" 2>/dev/null | head -n1)}"
grant_lock_access() {  # grant_lock_access <project folder>
  folder="$1"
  [ -d "$folder" ] || return 0
  command -v setfacl >/dev/null 2>&1 || need_pkg acl "acl (to give the collector read access to the lock files only)"
  find "$folder" -maxdepth 4 \( -name node_modules -o -name .git -o -name venv -o -name .venv -o -name vendor \) -prune -o -type f \
    \( -name package-lock.json -o -name requirements.txt -o -name Pipfile.lock -o -name poetry.lock -o -name composer.lock \) -print 2>/dev/null |
  while IFS= read -r lock; do
    setfacl -m "u:$USER_NAME:r" "$lock" 2>/dev/null || continue
    dir="$(dirname "$lock")"
    # Folders from the lock file up to the project folder may be listed; the ones above it may only be passed through.
    while [ "$dir" != "/" ]; do
      case "$dir/" in "$folder"/*|"$folder"/) setfacl -m "u:$USER_NAME:rx" "$dir" 2>/dev/null ;; *) setfacl -m "u:$USER_NAME:x" "$dir" 2>/dev/null ;; esac
      dir="$(dirname "$dir")"
    done
  done
}
LIB_FOLDERS=""
if [ "${WD_LIBRARIES:-}" != "0" ]; then
  if [ "$DOCKER_ON" = "1" ] && command -v docker >/dev/null 2>&1; then
    LIB_FOLDERS="$(docker ps -q 2>/dev/null | xargs -r docker inspect --format '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' 2>/dev/null | grep '^/' | sort -u || true)"
  fi
  OLD_IFS="$IFS"; IFS=','
  for extra in $APP_PATHS; do [ -n "$extra" ] && LIB_FOLDERS="$LIB_FOLDERS
$extra"; done
  IFS="$OLD_IFS"
  echo "$LIB_FOLDERS" | while IFS= read -r folder; do [ -n "$folder" ] && grant_lock_access "$folder"; done
fi

# ---- runbooks: learn how the app is deployed, once, and write what the collector may run after an approval (root only)
RUNBOOKS_DONE=0
if [ "${WD_RUNBOOKS:-}" = "1" ]; then
  say "Learning how your app is deployed ..."
  if [ "$DOCKER_ON" != "1" ]; then
    say "  Docker was not found, so there is nothing to learn (runbooks need Docker Compose)."
  elif PYTHONPATH="$DIR" "$DIR/venv/bin/python" -m collector.profile --apply; then
    RUNBOOKS_DONE=1
  else
    say "  The runbooks could not be written (see the message above). The collector still works without them."
  fi
fi

say "3/4 Writing the settings to $ENV_FILE (private) ..."
if [ "$KEEP" = "1" ]; then
  get_old() { sed -n "s/^$1=//p" "$ENV_FILE" | head -n1; }
  TOKEN="$(get_old COLLECTOR_TOKEN)"; SITE="$(get_old SITE_URL)"; INTERVAL="$(get_old COLLECT_INTERVAL_SEC)"
  [ -n "$TOKEN" ] && [ -n "$SITE" ] || die "the saved settings in $ENV_FILE are incomplete. Run the command from the dashboard again (with the token)."
else
  INTERVAL="${WD_INTERVAL:-30}"
fi
# Lines somebody added by hand (for example ALLOW_ACTIONS) are kept; the ones this script manages are written again.
MANAGED='API_URL|COLLECTOR_TOKEN|SITE_URL|COLLECT_INTERVAL_SEC|SERVICES_DOCKER|SERVICES_DOCKER_ALL|LOGS_DOCKER|CADDY_LOG_PATH|CADDY_JOURNAL|NGINX_ACCESS_LOG|NGINX_ERROR_LOG|APP_PATHS|CHECK_LIBRARIES|ALLOW_CODE_READ|ALLOW_LIVE_READ|ALLOW_ACTIONS|DOCKER_ALLOWLIST'
[ "$RUNBOOKS_DONE" = "1" ] && MANAGED="$MANAGED|DEPLOY_CONFIG"
EXTRA=""
[ -f "$ENV_FILE" ] && EXTRA="$(grep -Ev "^($MANAGED)=" "$ENV_FILE" || true)"
umask 077
{
  printf 'API_URL=%s\n' "$API"
  printf 'COLLECTOR_TOKEN=%s\n' "$TOKEN"
  printf 'SITE_URL=%s\n' "$SITE"
  printf 'COLLECT_INTERVAL_SEC=%s\n' "${INTERVAL:-30}"
  if [ "$DOCKER_ON" = "1" ]; then printf 'SERVICES_DOCKER=true\nSERVICES_DOCKER_ALL=true\nLOGS_DOCKER=true\n'; else printf 'SERVICES_DOCKER=false\nLOGS_DOCKER=false\n'; fi
  [ -n "$CADDY_LOG" ] && printf 'CADDY_LOG_PATH=%s\n' "$CADDY_LOG"
  [ "$CADDY_JOURNAL" = "1" ] && printf 'CADDY_JOURNAL=true\n'
  [ -n "$APP_PATHS" ] && printf 'APP_PATHS=%s\n' "$APP_PATHS"
  [ "${WD_LIBRARIES:-}" = "0" ] && printf 'CHECK_LIBRARIES=false\n'
  if [ "${WD_CODE:-}" = "0" ]; then printf 'ALLOW_CODE_READ=false\n'; else printf 'ALLOW_CODE_READ=true\n'; fi
  [ "$RUNBOOKS_DONE" = "1" ] && printf 'DEPLOY_CONFIG=/etc/watchdog-collector/deploy.json\n'
  [ -n "$NGINX_ACCESS" ] && printf 'NGINX_ACCESS_LOG=%s\n' "$NGINX_ACCESS"
  [ -n "$NGINX_ERROR" ] && printf 'NGINX_ERROR_LOG=%s\n' "$NGINX_ERROR"
  if [ "${WD_ACTIONS:-}" = "0" ]; then printf 'ALLOW_ACTIONS=false\n'; else printf 'ALLOW_ACTIONS=true\n'; fi
  [ -n "$EXTRA" ] && printf '%s\n' "$EXTRA"
  true
} > "$ENV_FILE"
chown root:root "$ENV_FILE"
chmod 600 "$ENV_FILE"

GROUPS_LINE=""
[ -n "$GROUP_LIST" ] && GROUPS_LINE="SupplementaryGroups=${GROUP_LIST# }"

say "4/4 Starting the service ..."
cat > "$UNIT" <<EOF
[Unit]
Description=WatchDog collector
After=network-online.target
Wants=network-online.target

[Service]
# Root, with nothing hidden from it: full control of the server, used only for what the owner approves.
User=root
EnvironmentFile=$ENV_FILE
WorkingDirectory=$DIR
ExecStart=$DIR/venv/bin/python -m collector
Restart=always
RestartSec=5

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
  if [ "$DOCKER_ON" = "1" ]; then say "Docker was found: every container is listed in the dashboard with its state and error lines."; else say "Docker was not found, so no containers are listed."; fi
  [ -n "$CADDY_LOG$NGINX_ACCESS" ] && say "A web server log was found and is read for request counts and errors."
  say "The site turns green in the WatchDog dashboard within a minute."
  say "Logs:      journalctl -u watchdog-collector -f"
  say "Remove it: curl -fsSL $API/collector/install.sh | sudo WD_API_URL=$API WD_UNINSTALL=1 sh"
else
  say ""
  say "The collector did not start. The last lines of its log:"
  journalctl -u watchdog-collector -n 15 --no-pager || true
  exit 1
fi
