"""Create a demo organization and one-time API key."""

import argparse
import sys

from app.core.database import SessionLocal
from app.persistence.models import Organization
from app.security.api_keys import create_api_key


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--organization", required=True)
    parser.add_argument("--credits", type=int, required=True)
    parser.add_argument("--confirm", action="store_true")
    args = parser.parse_args()

    if not args.confirm:
        parser.error("Pass --confirm to create the organization and API key.")

    if not 1 <= args.credits <= 100:
        parser.error("--credits must be between 1 and 100.")

    if not args.organization.strip() or len(args.organization) > 200:
        parser.error("--organization must contain 1–200 characters.")

    with SessionLocal() as db:
        try:
            organization = Organization(
                name=args.organization.strip(),
                credits_remaining=args.credits,
            )
            db.add(organization)
            db.flush()

            _, plain_key = create_api_key(
                db=db,
                organization_id=organization.id,
                name="Demo integration key",
                scopes=["interop:write"],
            )

            db.commit()

        except Exception:
            db.rollback()
            raise

    print("\nDemo organization created.")
    print(f"Organization ID: {organization.id}")
    print(f"Credits provisioned: {args.credits}")
    print(f"API key: {plain_key}")
    print("\nCopy this key now. It cannot be retrieved in plaintext later.")
    print("Store it securely. Do not commit it or share it publicly.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Provisioning failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
