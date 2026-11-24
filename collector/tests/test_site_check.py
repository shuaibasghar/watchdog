"""check_site against a real local HTTP server: statuses, redirects, proxies, and the total deadline."""

import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from collector import site_check
from collector.site_check import check_site


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silence
        pass

    def do_GET(self):
        path = self.path
        if path.startswith("/status/"):
            self.send_response(int(path.split("/")[2]))
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif path == "/loop":
            self.send_response(302)
            self.send_header("Location", "/loop")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/status/200")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif path == "/drip":  # headers one byte at a time, each well inside the per-step timeout
            self.wfile.write(b"HTTP/1.1 200 OK\r\n")
            for _ in range(200):
                try:
                    self.wfile.write(b"X-A: b\r\n")
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.1)
            self.wfile.write(b"\r\n")


@pytest.fixture()
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_ok_is_up_with_a_time(server):
    c = check_site(server + "/status/200")
    assert (c.is_up, c.http_status) == (True, 200) and c.response_time_ms is not None


def test_4xx_is_up_5xx_is_down(server):
    assert check_site(server + "/status/404").is_up is True
    c = check_site(server + "/status/503")
    assert (c.is_up, c.http_status) == (False, 503)


def test_redirect_is_followed(server):
    assert check_site(server + "/redirect").http_status == 200


def test_redirect_loop_is_down_without_status(server):
    c = check_site(server + "/loop")
    assert (c.is_up, c.http_status, c.response_time_ms, c.error_kind) == (False, None, None, "redirects")


def test_an_answer_has_no_error_kind(server):
    assert check_site(server + "/status/503").error_kind is None


def test_refused_connection_is_down():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    c = check_site(f"http://127.0.0.1:{port}/")
    assert (c.is_up, c.error_kind) == (False, "refused")


def test_unresolvable_name_is_dns():
    c = check_site("http://no-such-host.invalid/")
    assert (c.is_up, c.error_kind) == (False, "dns")


@pytest.mark.parametrize("url", ["", "not a url", "ftp://x/"])
def test_an_unusable_address_is_unknown_not_down(url):
    c = check_site(url)
    assert (c.is_up, c.error_kind) == (None, "bad_url")


def test_a_silent_server_is_a_timeout():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(5)  # accepts the connection at the OS level and never answers
    try:
        c = check_site(f"http://127.0.0.1:{s.getsockname()[1]}/", timeout_sec=0.5)
    finally:
        s.close()
    assert (c.is_up, c.error_kind) == (False, "timeout")


@pytest.mark.parametrize("url", ["", "not a url", "http://", "http://exa mple.com", "ftp://x/", "http://\u0000bad/"])
def test_bad_addresses_never_raise(url):
    c = check_site(url)
    assert c.http_status is None and c.is_up is not True and c.error_kind is not None


def test_proxy_variables_are_ignored(server, monkeypatch):
    # A proxy that does not exist: if it were used, the check to the local server would fail.
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    monkeypatch.setenv("NO_PROXY", "")
    assert check_site(server + "/status/200").is_up is True


def test_total_deadline_cuts_a_slow_drip(server, monkeypatch):
    monkeypatch.setattr(site_check, "TOTAL_DEADLINE_SEC", 1.0)
    started = time.perf_counter()
    c = check_site(server + "/drip", timeout_sec=5.0)
    took = time.perf_counter() - started
    assert (c.is_up, c.http_status, c.error_kind) == (False, None, "deadline")
    # the drip would last 20 s and every step stays inside the 5 s step timeout; the deadline is 5 s (max of both)
    assert took < 8
