"""The causes the agent may name. A fixed list, so diagnoses can be scored and compared.

The ids are the same as `root_cause` in eval/cases.yaml.
"""

CAUSES: dict[str, str] = {
    "container_crash": "The app container or process crashed or stopped.",
    "database_down": "The app runs but its database cannot be reached, so requests fail.",
    "slow_endpoint": "The app answers, but slowly (slow code or a slow dependency).",
    "error_spike": "A share of the requests fail with server errors (5xx) while the site is not fully down.",
    "runaway_process": "One process uses most of the CPU.",
    "memory_leak": "Memory use keeps growing until it runs out.",
    "log_growth": "The disk fills up because logs or files keep growing.",
    "collector_stopped": "The WatchDog collector stopped reporting, so the site cannot be seen at all.",
    "redundant_polling": "A client calls the API far more often than needed.",
    "traffic_spike": "Request volume jumped (a campaign, a crawler or an attack).",
    "other": "Something else. Say what in the explanation.",
    "unknown": "No cause can be named from the evidence.",
}

# One practical tip per cause, written here and not by the model, so advice is never invented. The reply adds it as a "Tip:" line.
TIPS: dict[str, str] = {
    "container_crash": "Look at the container's last log lines for why it stopped, and consider a restart policy (restart: unless-stopped) so it comes back by itself.",
    "database_down": "Check that the database container or service is running and has free disk space; the app cannot work without it.",
    "slow_endpoint": "Find the slowest page or query (the logs and traffic show which path) and add caching or an index there.",
    "error_spike": "Open the error lines to see which path fails, and check whether a recent deploy started it; a rollback may be the quickest way back.",
    "runaway_process": "Find the process using the CPU (top or docker stats); a stuck loop or a heavy job is the usual reason.",
    "memory_leak": "Memory that only grows needs a fix in the code; set a memory limit on the container so a leak restarts it instead of taking the server down.",
    "log_growth": "Rotate or delete old logs and set a size limit on them (for Docker, max-size in the logging options).",
    "collector_stopped": "Check the collector on the server: systemctl status watchdog-collector, and journalctl -u watchdog-collector for the reason.",
    "redundant_polling": "Ask the client that calls the same path again and again to poll less often, or cache that answer.",
    "traffic_spike": "Check whether the traffic is real (a campaign) or a crawler or attack; rate limiting at the proxy helps in both cases.",
}

# The same, by incident type, for what has been resolved.
TYPE_TIPS: dict[str, str] = {
    "site_down": "To catch this sooner, keep a restart policy on the container and watch the first minutes after every deploy.",
    "unreachable_outside": "Check the domain's DNS record and certificate, and that ports 80 and 443 are open in the firewall.",
    "slow_response": "Watch which path is slow and cache it; slowness often returns when traffic grows.",
    "high_cpu": "Find the process using the CPU; set CPU limits on containers so one cannot starve the rest.",
    "high_memory": "Set memory limits on containers and look for memory that keeps growing.",
    "disk_pressure": "Rotate logs and remove unused images (docker system prune) before the disk fills up again.",
    "error_spike": "Check what changed just before the errors began, usually a deploy.",
    "container_crash": "Add a restart policy and read the container's last log lines for the reason.",
    "collector_offline": "Make sure the collector service starts on boot (systemctl enable watchdog-collector).",
    "ssl_expiry": "Turn on automatic certificate renewal (Caddy does it by itself).",
    "domain_expiry": "Turn on auto-renew at the registrar and keep a payment method valid.",
    "suspected_attack": "Rate limit at the proxy and block the offending addresses.",
    "security_probe": "Block the addresses that probe, keep the software up to date, and never leave files such as .env reachable from the web.",
    "log_alert": "Read the exact lines, fix the cause they name (memory, disk, a crash or a certificate), and set a limit or an alert before it comes back.",
    "app_errors": "Ask me \"which file is this error in?\": I can read the code and prepare a fix for you to approve.",
    "vulnerable_libraries": "Update the listed libraries to the fixed version (npm update <name>, or change the version in requirements.txt), test, then redeploy. Do the serious ones first.",
    "outdated_packages": "Install the updates (sudo apt update && sudo apt upgrade) in a quiet hour, and restart if the server asks for it.",
    "redundant_polling": "Ask the client to poll less often or cache the answer.",
}


def tip_for(cause: str | None) -> str | None:
    return TIPS.get(cause or "")


# Causes that mean "I could not tell".
NO_CAUSE = {"unknown"}
