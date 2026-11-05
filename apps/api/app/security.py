import hashlib
import secrets


def generate_token() -> str:
    """Create a new random collector token.

    The plain token is shown once (it goes in the collector's .env as COLLECTOR_TOKEN).
    Only its hash is stored in the database, so a database leak does not leak tokens.
    """
    # 32 random bytes is far too large to brute-force; the "wd_" prefix just makes
    # the token easy to recognise (for example in a leaked config).
    return "wd_" + secrets.token_urlsafe(32)


def generate_verification_token() -> str:
    """Random value the user publishes in a DNS TXT record to prove they control a domain.

    Not a secret (it ends up in public DNS), but it must be unguessable so nobody else can
    pre-publish it for a hostname they do not own.
    """
    return secrets.token_urlsafe(24)


def hash_token(token: str) -> str:
    """Return the SHA-256 hex digest of a token.

    This is the value stored in sites.collector_token_hash. The API hashes the token the
    collector sends and looks the site up by that hash.

    SHA-256 is fine here (unlike for passwords) because the token is long and random, and
    the lookup must be fast and deterministic: the collector calls the API every few seconds.
    """
    return hashlib.sha256(token.encode()).hexdigest()
