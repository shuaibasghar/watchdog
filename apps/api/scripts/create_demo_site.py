"""Give a user a working demo site, so the dashboard has real data before the add-site screen
is connected to the API.

Run from apps/api (uses SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY from the repo .env):

    python -m scripts.create_demo_site --email you@example.com

It creates one active site in the user's own tenant (verified by an admin, so no DNS record is
needed) and prints a new collector token. Put the token in the repo .env as COLLECTOR_TOKEN and
start the demo site and the collector as usual. The token is shown once; only its hash is stored.
Run it again to get a fresh token for the same site.
"""

import argparse
import sys
from datetime import datetime, timezone

from app.db.client import get_supabase
from app.security import generate_token, hash_token

# A reserved name that real users cannot add (the API refuses ".test" hostnames), so it never
# collides with a customer's site or the seeded demo tenant's "localhost".
HOSTNAME = "demo.watchdog.test"
SITE_URL = "http://localhost:8081"


def find_user_id(db, email: str) -> str | None:
    """The auth user with this email. The admin API lists users page by page."""
    page = 1
    while True:
        users = db.auth.admin.list_users(page=page, per_page=200)
        for user in users:
            if (user.email or "").lower() == email:
                return str(user.id)
        if len(users) < 200:
            return None
        page += 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a demo site for a WatchDog user.")
    parser.add_argument("--email", required=True)
    args = parser.parse_args()
    email = args.email.strip().lower()

    try:
        db = get_supabase()
        user_id = find_user_id(db, email)
        if user_id is None:
            print(f"No user with the email {email}. Create one with scripts.create_user first.")
            return 1

        membership = db.table("tenant_members").select("tenant_id").eq("user_id", user_id).limit(1).execute().data
        if not membership:
            print("This user has no organization yet. Log in once and finish onboarding first.")
            return 1
        tenant_id = membership[0]["tenant_id"]

        token = generate_token()
        fields = {
            "name": "Demo Site",
            "url": SITE_URL,
            "status": "active",
            "verified_at": datetime.now(timezone.utc).isoformat(),
            "verification_method": "admin",
            "collector_token_hash": hash_token(token),
            "settings": {"runtime": "docker", "proxy": "none", "containers": ["watchdog-demo-site"]},
        }
        existing = (
            db.table("sites").select("id").eq("tenant_id", tenant_id).eq("hostname", HOSTNAME).limit(1).execute().data
        )
        if existing:
            db.table("sites").update(fields).eq("id", existing[0]["id"]).execute()
            print(f"Updated the demo site ({existing[0]['id']}) with a new token.")
        else:
            created = db.table("sites").insert({"tenant_id": tenant_id, "hostname": HOSTNAME, **fields}).execute().data[0]
            print(f"Created the demo site ({created['id']}).")
    except Exception as exc:
        print(f"Could not create the demo site: {exc}")
        return 1

    print()
    print("Put this in the repo .env (shown only once):")
    print(f"COLLECTOR_TOKEN={token}")
    print(f"SITE_URL={SITE_URL}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
