"""Create a dashboard user directly, until the sign up page exists.

Run from apps/api (uses SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY from the repo .env):

    python -m scripts.create_user --email you@example.com
    python -m scripts.create_user --email you@example.com --tenant-name "My Company"

The password is asked for without echo, so it never lands in the shell history. The email
is marked as confirmed, so the user can log in right away. With --tenant-name the user also
gets a tenant they own; without it they have no tenant yet and the API answers 403 until
onboarding creates one.
"""

import argparse
import getpass
import sys

from app.db.client import get_supabase

MIN_PASSWORD_LENGTH = 8


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a WatchDog dashboard user.")
    parser.add_argument("--email", required=True)
    parser.add_argument("--tenant-name", help="also create a tenant with this name and make the user its owner")
    args = parser.parse_args()

    email = args.email.strip().lower()
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        print("That does not look like an email address.")
        return 1

    password = getpass.getpass("Password: ")
    if len(password) < MIN_PASSWORD_LENGTH:
        print(f"The password must be at least {MIN_PASSWORD_LENGTH} characters.")
        return 1
    if getpass.getpass("Repeat password: ") != password:
        print("The passwords do not match.")
        return 1

    try:
        db = get_supabase()
        created = db.auth.admin.create_user({"email": email, "password": password, "email_confirm": True})
    except Exception as exc:
        # For example: already registered, password too weak, or the keys in .env are missing.
        print(f"Could not create the user: {exc}")
        return 1

    user_id = created.user.id
    print(f"Created user {email} ({user_id})")

    if args.tenant_name:
        try:
            tenant = db.table("tenants").insert({"name": args.tenant_name.strip()}).execute().data[0]
            db.table("tenant_members").insert(
                {"tenant_id": tenant["id"], "user_id": str(user_id), "role": "owner"}
            ).execute()
        except Exception as exc:
            print(f"The user exists, but the tenant could not be created: {exc}")
            return 1
        print(f"Created tenant '{args.tenant_name.strip()}' ({tenant['id']}) with this user as owner")
    return 0


if __name__ == "__main__":
    sys.exit(main())
