"""Certificate expiry against a real local TLS server with certificates made for the test."""

import ipaddress
import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone

import pytest
from collector import cert_check
from collector.cert_check import EXPIRED, CertWatcher, days_left

x509 = pytest.importorskip("cryptography.x509")
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

NOW = datetime.now(timezone.utc)


def make_cert(tmp_path, name, not_before, not_after, host="localhost"):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    cert = (
        x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(not_before).not_valid_after(not_after)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(host), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / f"{name}.pem", tmp_path / f"{name}.key"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    return str(cert_file), str(key_file)


def serve(cert_file, key_file):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert_file, key_file)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)
    stop = threading.Event()

    def loop():
        sock.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = sock.accept()
            except (TimeoutError, OSError):
                continue
            try:
                ctx.wrap_socket(conn, server_side=True).close()
            except (ssl.SSLError, OSError):
                conn.close()

    threading.Thread(target=loop, daemon=True).start()
    return sock, stop


@pytest.fixture
def https(tmp_path, monkeypatch):
    """Serve a certificate that the check trusts, and give back its address."""
    started = []

    def start(not_before, not_after):
        cert_file, key_file = make_cert(tmp_path, f"c{len(started)}", not_before, not_after)
        sock, stop = serve(cert_file, key_file)
        started.append((sock, stop))
        real = ssl.create_default_context
        monkeypatch.setattr(cert_check.ssl, "create_default_context", lambda *a, **k: real(cafile=cert_file))
        return f"https://localhost:{sock.getsockname()[1]}/"

    yield start
    for sock, stop in started:
        stop.set()
        sock.close()


def test_a_valid_certificate_gives_the_days_left(https):
    assert days_left(https(NOW - timedelta(days=10), NOW + timedelta(days=30, hours=2))) == 30


def test_the_last_day_is_zero_not_expired(https):
    assert days_left(https(NOW - timedelta(days=60), NOW + timedelta(hours=5))) == 0


def test_an_expired_certificate_is_minus_one(https):
    assert days_left(https(NOW - timedelta(days=60), NOW - timedelta(days=3))) == EXPIRED


def test_a_certificate_the_check_does_not_trust_says_nothing_about_expiry(tmp_path):
    cert_file, key_file = make_cert(tmp_path, "self", NOW - timedelta(days=1), NOW + timedelta(days=5))
    sock, stop = serve(cert_file, key_file)
    try:
        assert days_left(f"https://localhost:{sock.getsockname()[1]}/") is None  # self-signed: not an expiry matter
    finally:
        stop.set()
        sock.close()


@pytest.mark.parametrize("url", ["", "http://localhost/", "ftp://x", "https://", "https://localhost:notaport/", "not a url", "https://[::1"])
def test_addresses_that_cannot_be_checked_give_none(url):
    assert days_left(url) is None


def test_a_closed_port_and_an_unknown_name_give_none():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    assert days_left(f"https://127.0.0.1:{port}/", timeout=1) is None
    assert days_left("https://no-such-host.invalid/", timeout=1) is None


def test_a_server_that_speaks_no_tls_gives_none():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    threading.Thread(target=lambda: s.accept()[0].sendall(b"HTTP/1.1 200 OK\r\n\r\n"), daemon=True).start()
    try:
        assert days_left(f"https://127.0.0.1:{s.getsockname()[1]}/", timeout=1) is None
    finally:
        s.close()


# ---- how often it asks

class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def watcher(answers, url="https://shop.example/"):
    it, calls = iter(answers), []

    def check(u):
        calls.append(u)
        a = next(it)
        if isinstance(a, Exception):
            raise a
        return a

    clock = Clock()
    return CertWatcher(url, check, clock), clock, calls


def test_it_asks_once_and_then_only_every_six_hours():
    w, clock, calls = watcher([40, 39])
    assert w.read() == 40 and w.read() == 40 and len(calls) == 1
    clock.t += 6 * 3600 - 1
    assert w.read() == 40 and len(calls) == 1
    clock.t += 2
    assert w.read() == 39 and len(calls) == 2


def test_a_failed_check_keeps_the_last_answer_and_retries_after_an_hour():
    w, clock, calls = watcher([40, None, 38])
    w.read()
    clock.t += 6 * 3600 + 1
    assert w.read() == 40 and len(calls) == 2  # failed: the old answer stays
    clock.t += 3599
    assert w.read() == 40 and len(calls) == 2
    clock.t += 2
    assert w.read() == 38 and len(calls) == 3


def test_a_check_that_raises_never_raises_out_of_the_watcher():
    w, _, _ = watcher([RuntimeError("boom")])
    assert w.read() is None


def test_a_plain_http_site_is_never_asked():
    w, _, calls = watcher([1], url="http://shop.example/")
    assert w.enabled is False and w.read() is None and calls == []


def test_the_first_answer_can_be_none_and_is_sent_as_nothing():
    w, _, _ = watcher([None])
    assert w.read() is None
