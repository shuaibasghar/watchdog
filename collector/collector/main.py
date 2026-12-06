import logging
import os
import signal
import sys
import threading
import time
from datetime import datetime, timezone

from pydantic import ValidationError

from collector import probes
from collector.actions import DockerApi, DockerCli, Executor, Pm2, ShowAll, run_program_merged
from collector.livepoller import LiveReadApi, run_live_poller
from collector.cert_check import CertWatcher
from collector.commands import CommandApi, run_poller
from collector.config import Settings, get_settings
from collector.detect import EnvironmentReporter, Probe, detect
from collector.discover import find_access_logs
from collector.logs import LogReader
from collector.metrics import collect_system_metrics, prime
from collector.sender import Sender, build_payload
from collector.services import ServiceReader
from collector.site_check import check_site
from collector.codepoller import CodeReadApi, run_code_poller
from collector.libraries import LibrariesReporter, compose_folders, read_libraries
from collector.profile import RunbooksReporter, read_report
from collector.updates import UpdatesReporter, read_updates

log = logging.getLogger("collector")


def collect_and_send(settings: Settings, sender: Sender, reader: ServiceReader | None = None, logs: LogReader | None = None,
    certs: CertWatcher | None = None, environment: EnvironmentReporter | None = None, updates: UpdatesReporter | None = None,
    libraries: LibrariesReporter | None = None, runbooks: RunbooksReporter | None = None,
) -> None:
    """One cycle: measure the server, check the site, send the result."""
    # Taken before the measurements so a slow site check does not shift the sample time.
    collected_at = datetime.now(timezone.utc)
    metrics = collect_system_metrics(settings.disk_path)
    check = check_site(settings.site_url)
    services = reader.read(collected_at) if reader else None
    lines = _read_logs(logs)
    traffic = logs.traffic if logs is not None and lines is not None else None
    ssl_days_left = _read_certificate(certs)
    sender.send(build_payload(collected_at, metrics, check, services, lines, traffic, ssl_days_left, environment.read() if environment else None, updates.read() if updates else None, libraries.read() if libraries else None, runbooks.read() if runbooks else None))
    # No response (site down) means no response time; show a dash instead of "Nonems".
    response = f"{check.response_time_ms}ms" if check.response_time_ms is not None else "-"
    log.info(
        "up=%s status=%s response=%s cpu=%s%% ram=%s%% disk=%s%% waiting=%d",
        check.is_up, check.http_status, response,
        metrics.cpu_percent, metrics.ram_percent, metrics.disk_percent, sender.buffered,
    )


def _read_certificate(certs: CertWatcher | None) -> int | None:
    """Days left on the certificate. A problem with it must never cost the sample its metrics."""
    if certs is None:
        return None
    try:
        return certs.read()
    except Exception:
        log.exception("could not check the certificate, sending the sample without it")
        return None


def _read_logs(logs: LogReader | None) -> list[dict] | None:
    """The error lines of this cycle. A problem with them must never cost the sample its metrics."""
    if logs is None or not logs.enabled:
        return None
    try:
        return logs.read()
    except Exception:
        log.exception("could not read the logs, sending the sample without them")
        return None


def build_docker(settings: Settings):
    """The Docker connection is the HTTP address if one is set, else the local socket, else the docker program."""
    if settings.docker_url or os.path.exists(settings.docker_socket):
        return DockerApi(settings.docker_url, settings.docker_socket)
    return DockerCli()


def build_executor(settings: Settings, containers=None, pm2: Pm2 | None = None) -> Executor:
    return Executor(
        containers=containers or build_docker(settings), pm2=pm2 or Pm2(), pm2_allowlist=settings.pm2_names,
        site_url=settings.site_url, verify_sec=settings.action_verify_sec,
        deploy_config=settings.deploy_config, deploy_verify_sec=settings.deploy_verify_sec,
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

    # Approved actions are handled in their own thread: a restart can take a minute, and the samples must keep
    # coming, because they are what shows whether it worked.
    containers, pm2 = build_docker(settings), Pm2()
    # What is REPORTED may be every container; actions use the plain `containers` (any container, after the owner's approval).
    shown = ShowAll(containers) if settings.services_docker_all else containers
    reader = ServiceReader(shown, pm2, settings.pm2_monitored, docker=settings.services_docker)
    caddy_log, nginx_access, nginx_error = settings.caddy_log_path, settings.nginx_access_log, settings.nginx_error_log
    if settings.auto_find_logs and not (caddy_log and nginx_access):
        # Nobody said where the web server's log is: look in the usual places. What was set by hand always wins.
        found = find_access_logs()
        caddy_log, nginx_access, nginx_error = caddy_log or found["caddy"], nginx_access or found["nginx_access"], nginx_error or found["nginx_error"]
        if any(found.values()):
            log.info("found web server logs by itself: %s", ", ".join(f"{k}={v}" for k, v in found.items() if v))
    logs = LogReader(
        caddy=caddy_log, nginx_access=nginx_access, nginx_error=nginx_error,
        containers=shown, docker=settings.logs_docker and settings.services_docker, caddy_journal=settings.caddy_journal and not caddy_log,
    )
    certs = CertWatcher(settings.site_url)
    probe = Probe(
        caddy_log_path=caddy_log, caddy_journal=settings.caddy_journal, nginx_access_log=nginx_access,
        services_docker=settings.services_docker, pm2_monitor_set=bool(settings.pm2_monitored or settings.pm2_names),
    )
    environment = EnvironmentReporter(lambda: detect(shown, pm2, probe), time.monotonic)
    updates = UpdatesReporter(read_updates, time.monotonic) if settings.check_updates else None

    def library_roots() -> list[str]:
        # The folders Compose started the containers from, then the ones listed by hand.
        try:
            names = list(shown.list_monitored()) if settings.services_docker else []
        except Exception:  # noqa: BLE001 - without Docker only the listed folders are used
            names = []
        return compose_folders(shown, names) + [p.strip() for p in settings.app_paths.split(",") if p.strip()]

    libraries = LibrariesReporter(lambda: read_libraries(library_roots()), time.monotonic) if settings.check_libraries else None
    # What the install command learned about how the app is deployed (if it was run with WD_RUNBOOKS=1), shown to the owner.
    runbooks = RunbooksReporter(read_report, time.monotonic)
    commands = CommandApi(settings.api_url, settings.collector_token)
    poller = threading.Thread(
        target=run_poller, args=(commands, build_executor(settings, containers, pm2)), name="commands", daemon=True,
        kwargs={"allow_actions": settings.allow_actions, "interval_sec": settings.command_poll_sec, "stop": stop},
    )
    poller.start()
    if settings.allow_code_read:
        threading.Thread(
            target=run_code_poller, args=(CodeReadApi(settings.api_url, settings.collector_token), library_roots, stop), name="code-reads", daemon=True,
        ).start()
        log.info("the assistant may read the website's code when the owner has allowed it for the site")
    if settings.allow_live_read:
        host = probes.Host(
            docker=containers.http if isinstance(containers, DockerApi) and settings.services_docker else None, run=run_program_merged,
            roots=library_roots, site_url=settings.site_url,
        )
        threading.Thread(target=run_live_poller, args=(LiveReadApi(settings.api_url, settings.collector_token), host, stop), name="live-reads", daemon=True).start()
        log.info("the assistant may ask this server live read-only questions (WD_LIVE=0 turns it off)")

    prime()
    stop.wait(1)  # let the CPU counters cover a moment before the first reading

    next_run = time.monotonic()
    while not stop.is_set():
        try:
            collect_and_send(settings, sender, reader, logs, certs, environment, updates, libraries, runbooks)
        except Exception:
            # One bad cycle (a psutil error, a bug) must never stop the collector.
            log.exception("cycle failed, continuing")

        # Fixed rate, not "sleep after work", so the interval does not drift. If a cycle ran
        # past its slot (a slow site), skip the missed slots instead of sending a burst.
        # Paused by the owner (to save database space): only ask now and then whether it may start again.
        next_run += settings.paused_check_sec if sender.paused else interval
        now = time.monotonic()
        while next_run <= now:
            next_run += interval
        stop.wait(next_run - now)

    poller.join(timeout=5)
    commands.close()
    sender.close()
    log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(run())
