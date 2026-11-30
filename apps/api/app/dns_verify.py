from enum import Enum

import dns.exception
import dns.resolver

RECORD_PREFIX = "_watchdog."
VALUE_PREFIX = "watchdog-verify="

LOOKUP_TIMEOUT_SEC = 3.0
LOOKUP_LIFETIME_SEC = 5.0


class DnsResult(Enum):
    VERIFIED = "verified"    # a TXT record with the expected value exists
    NOT_FOUND = "not_found"  # the lookup worked but the record is missing or has another value
    ERROR = "error"          # the lookup itself failed (timeout, no nameserver); try again later


def txt_record_name(hostname: str) -> str:
    """Where the user must add the record. Verifying app.example.com does not verify
    example.com, because the record name includes the full hostname."""
    return f"{RECORD_PREFIX}{hostname}"


def txt_record_value(token: str) -> str:
    return f"{VALUE_PREFIX}{token}"


# Public resolvers, asked in this order. The server's own resolver is NOT used: it may keep an old "no such record" answer for
# a long time, or filter names, and then a record that is really there would look missing (and a verified site could even be
# suspended by the periodic re-check).
PUBLIC_RESOLVERS = ("1.1.1.1", "8.8.8.8", "9.9.9.9")


def _lookup(resolver: dns.resolver.Resolver, hostname: str, token: str) -> DnsResult:
    resolver.timeout = LOOKUP_TIMEOUT_SEC
    resolver.lifetime = LOOKUP_LIFETIME_SEC

    try:
        answers = resolver.resolve(txt_record_name(hostname), "TXT")
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        # The name or the TXT record does not exist (yet). Usually DNS has not propagated.
        return DnsResult.NOT_FOUND
    except dns.exception.DNSException:
        # Timeout, SERVFAIL, no reachable nameserver, malformed name.
        return DnsResult.ERROR

    expected = txt_record_value(token)
    for record in answers:
        # One TXT record can be split into several strings (long values, or a DNS provider
        # that splits them); joined together they are the record's value.
        value = b"".join(record.strings).decode("utf-8", errors="ignore").strip()
        if value == expected:
            return DnsResult.VERIFIED
    return DnsResult.NOT_FOUND


def check_txt(hostname: str, token: str, resolver: dns.resolver.Resolver | None = None) -> DnsResult:
    """Look up the TXT records at _watchdog.<hostname> and look for the expected value.

    With no resolver given, the public resolvers are asked one after the other: the record counts as found as soon as ONE of
    them shows it, "not found" needs at least one of them to have answered, and "error" means none of them answered."""
    if resolver is not None:
        return _lookup(resolver, hostname, token)

    answered = False
    for address in PUBLIC_RESOLVERS:
        public = dns.resolver.Resolver(configure=False)
        public.nameservers = [address]
        result = _lookup(public, hostname, token)
        if result is DnsResult.VERIFIED:
            return result
        if result is DnsResult.NOT_FOUND:
            answered = True
    return DnsResult.NOT_FOUND if answered else DnsResult.ERROR
