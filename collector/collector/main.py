import logging
import signal
import sys
import threading
import time
from datetime import datetime, timezone

from pydantic import ValidationError

from collector.config import Settings, get_settings
from collector.metrics import collect_system_metrics, prime
from collector.sender import Sender, build_payload
from collector.site_check import check_site

log = logging.getLogger("collector")


def collect_and_send(settings: Settings, sender: Sender) -> None:
    """One cycle: measure the server, check the site, send the result."""
    # Taken before the measurements so a slow site check does not shift the sample time.
    collected_at = datetime.now(timezone.utc)
    metrics = collect_system_metrics(settings.disk_path)
    check = check_site(settings.site_url)
    sender.send(build_payload(collected_at, metrics, check))
    # No response (site down) means no response time; show a dash instead of "Nonems".
    response = f"{check.response_time_ms}ms" if check.response_time_ms is not None else "-"
    log.info(
        "up=%s status=%s response=%s cpu=%s%% ram=%s%% disk=%s%% waiting=%d",
        check.is_up, check.http_status, response,
        metrics.cpu_percent, metrics.ram_percent, metrics.disk_percent, sender.buffered,
    )


def run() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx logs every request at INFO, which doubles the lines per cycle. Our own line says it all.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    try:
        settings = get_settings()
    except ValidationError as exc:
        # Say which setting is wrong, without echoing values (one of them is the token).
        for error in exc.errors():
            log.error("bad setting %s: %s", str(error["loc"][0]).upper(), error["msg"])
        return 1

    # Ctrl+C and `docker stop` set the flag; the loop then finishes the current cycle and exits.
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    log.info("starting: site=%s api=%s every %ss", settings.site_url, settings.api_url, settings.collect_interval_sec)
    sender = Sender(settings.api_url, settings.collector_token)
    interval = settings.collect_interval_sec

    prime()
    stop.wait(1)  # let the CPU counters cover a moment before the first reading

    next_run = time.monotonic()
    while not stop.is_set():
        try:
            collect_and_send(settings, sender)
        except Exception:
            # One bad cycle (a psutil error, a bug) must never stop the collector.
            log.exception("cycle failed, continuing")

        # Fixed rate, not "sleep after work", so the interval does not drift. If a cycle ran
        # past its slot (a slow site), skip the missed slots instead of sending a burst.
        next_run += interval
        now = time.monotonic()
        while next_run <= now:
            next_run += interval
        stop.wait(next_run - now)

    sender.close()
    log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(run())
