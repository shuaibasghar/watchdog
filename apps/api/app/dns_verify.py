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


def check_txt(hostname: str, token: str, resolver: dns.resolver.Resolver | None = None) -> DnsResult:
    """Look up the TXT records at _watchdog.<hostname> and look for the expected value."""
    if resolver is None:
        resolver = dns.resolver.Resolver()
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
