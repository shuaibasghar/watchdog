"""Finds the web server's access log by itself when nobody said where it is.

People do not know where their log is, and it differs between servers. This tries the usual places, then every file in the usual
folders that looks like an access log, and uses the first one it can read. Nothing is guessed beyond that and nothing outside the
list is opened: a path that is not in the list below, or that cannot be read by this user, is simply not used.

Two more sources need no path at all: a web server that runs in a Docker container writes its access log to the container's output,
which the log reader takes from Docker (see `LogReader._from_containers`).
"""

import glob
import os
from collections.abc import Callable

# In the order tried. The first readable file of each kind is used.
CADDY_PATHS = (
    "/var/log/caddy/access.log", "/var/log/caddy/caddy.log", "/var/log/caddy/*.log", "/var/log/caddy/*access*.log",
    "/data/logs/caddy/access.log", "/srv/caddy/logs/access.log", "/opt/caddy/logs/access.log",
)
NGINX_ACCESS_PATHS = (
    "/var/log/nginx/access.log", "/var/log/nginx/*access*.log", "/usr/local/nginx/logs/access.log", "/usr/local/openresty/nginx/logs/access.log",
    "/opt/nginx/logs/access.log", "/srv/nginx/logs/access.log", "/var/log/nginx/*.log",
)
NGINX_ERROR_PATHS = ("/var/log/nginx/error.log", "/usr/local/nginx/logs/error.log", "/opt/nginx/logs/error.log")
MAX_CANDIDATES = 50


def _first_readable(patterns: tuple[str, ...], exists: Callable[[str], bool], expand: Callable[[str], list[str]], skip: tuple[str, ...] = ()) -> str:
    for pattern in patterns:
        # A pattern with a star is expanded (sorted, so the choice is stable); a plain path is itself.
        for path in (sorted(expand(pattern))[:MAX_CANDIDATES] if "*" in pattern else [pattern]):
            if skip and any(word in os.path.basename(path).lower() for word in skip):
                continue
            if exists(path) and os.access(path, os.R_OK):
                return path
    return ""


def find_access_logs(exists: Callable[[str], bool] = os.path.isfile, expand: Callable[[str], list[str]] = glob.glob) -> dict[str, str]:
    """{"caddy": path, "nginx_access": path, "nginx_error": path}, with an empty string for what was not found."""
    return {
        "caddy": _first_readable(CADDY_PATHS, exists, expand),
        # The wide pattern at the end of the list must not pick up the error log as an access log.
        "nginx_access": _first_readable(NGINX_ACCESS_PATHS, exists, expand, skip=("error",)),
        "nginx_error": _first_readable(NGINX_ERROR_PATHS, exists, expand),
    }
