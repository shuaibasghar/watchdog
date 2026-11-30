import dns.resolver

from app import dns_verify
from app.dns_verify import DnsResult, check_txt


class _Answer:
    def __init__(self, value: str):
        self.strings = [value.encode()]


def _fake_resolver(behaviour: dict[str, object]):
    """A Resolver replacement: what each public address answers (a value, 'missing' or 'down')."""

    class Fake:
        def __init__(self, configure=True):
            self.nameservers: list[str] = []
            self.timeout = self.lifetime = 0

        def resolve(self, name, kind):
            what = behaviour[self.nameservers[0]]
            if what == "missing":
                raise dns.resolver.NXDOMAIN()
            if what == "down":
                raise dns.resolver.NoNameservers()
            return [_Answer(what)]  # type: ignore[arg-type]

    return Fake


def test_found_when_any_public_resolver_shows_the_record(monkeypatch):
    monkeypatch.setattr(dns_verify.dns.resolver, "Resolver", _fake_resolver({"1.1.1.1": "missing", "8.8.8.8": "watchdog-verify=abc", "9.9.9.9": "down"}))
    assert check_txt("dsgro.tech", "abc") is DnsResult.VERIFIED


def test_not_found_when_resolvers_answer_without_the_record(monkeypatch):
    monkeypatch.setattr(dns_verify.dns.resolver, "Resolver", _fake_resolver({"1.1.1.1": "missing", "8.8.8.8": "down", "9.9.9.9": "watchdog-verify=other"}))
    assert check_txt("dsgro.tech", "abc") is DnsResult.NOT_FOUND


def test_error_when_no_resolver_answers(monkeypatch):
    monkeypatch.setattr(dns_verify.dns.resolver, "Resolver", _fake_resolver({"1.1.1.1": "down", "8.8.8.8": "down", "9.9.9.9": "down"}))
    assert check_txt("dsgro.tech", "abc") is DnsResult.ERROR


def test_the_servers_own_resolver_is_never_used_by_default(monkeypatch):
    made = []

    class Spy(_fake_resolver({"1.1.1.1": "watchdog-verify=abc", "8.8.8.8": "missing", "9.9.9.9": "missing"})):  # type: ignore[misc]
        def __init__(self, configure=True):
            super().__init__(configure)
            made.append(configure)

    monkeypatch.setattr(dns_verify.dns.resolver, "Resolver", Spy)
    check_txt("dsgro.tech", "abc")
    assert made and all(c is False for c in made)  # configure=False: /etc/resolv.conf is not read
