import ipaddress
import re

MAX_HOSTNAME_LENGTH = 253

# One DNS label: letters, digits and inner hyphens, 1 to 63 characters.
LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

# Names that are never a real public site. "localhost" and the like would make the checker
# look at the machine it runs on; the example/test/invalid names are reserved by RFC 2606.
RESERVED_SUFFIXES = {
    "localhost", "local", "internal", "intranet", "lan", "home", "corp", "private",
    "test", "example", "invalid", "onion", "arpa",
}
RESERVED_DOMAINS = {"example.com", "example.net", "example.org"}


def normalize_hostname(raw: str) -> str:
    """Return the cleaned, lowercase ASCII hostname, or raise ValueError saying what is wrong.

    Accepts only a plain public hostname like "shop.example.pk". Rejects URLs, ports, paths,
    credentials, IP addresses, single-label and internal names, and wildcards. Unicode names
    are converted to punycode so the DNS record name is unambiguous.
    """
    value = (raw or "").strip().lower().rstrip(".")
    if not value:
        raise ValueError("hostname is required")
    if any(ch in value for ch in "/:@?#*\\ _") or "://" in value:
        raise ValueError("enter only the hostname, for example shop.example.com")

    try:
        value = value.encode("idna").decode("ascii")
    except UnicodeError:
        raise ValueError("hostname is not valid")
    if len(value) > MAX_HOSTNAME_LENGTH:
        raise ValueError("hostname is too long")

    try:
        ipaddress.ip_address(value)
    except ValueError:
        pass  # not an IP address, which is what we want
    else:
        raise ValueError("IP addresses are not allowed, use a domain name")

    labels = value.split(".")
    if len(labels) < 2:
        raise ValueError("hostname must include a domain, for example shop.example.com")
    if not all(LABEL_RE.match(label) for label in labels):
        raise ValueError("hostname is not valid")
    # The last label (the TLD) is never purely numeric; this also blocks forms like 127.1.
    if labels[-1].isdigit():
        raise ValueError("hostname is not valid")
    if labels[-1] in RESERVED_SUFFIXES or ".".join(labels[-2:]) in RESERVED_DOMAINS:
        raise ValueError("this hostname is reserved and cannot be monitored")
    return value
