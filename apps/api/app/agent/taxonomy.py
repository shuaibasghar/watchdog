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

# Causes that mean "I could not tell".
NO_CAUSE = {"unknown"}
