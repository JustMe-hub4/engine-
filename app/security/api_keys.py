"""Secure API-key generation, hashing and persistence."""

import hashlib
import hmac
import secrets
from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.config import settings
from app.persistence.models import APIKey

API_KEY_PREFIX = "fhir_live_"
API_KEY_LOOKUP_LENGTH = 16


def generate_api_key() -> str:
    """Generate a cryptographically secure API key."""

    return f"{API_KEY_PREFIX}{secrets.token_urlsafe(32)}"


def hash_api_key(plain_key: str) -> str:
    """Return the HMAC-SHA256 digest of an API key."""

    pepper = settings.api_key_pepper.get_secret_value()

    return hmac.new(
        pepper.encode("utf-8"),
        plain_key.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_api_key(plain_key: str, stored_hash: str) -> bool:
    """Verify an API key using constant-time digest comparison."""

    return hmac.compare_digest(hash_api_key(plain_key), stored_hash)


def create_api_key(
    db: Session,
    organization_id: UUID,
    name: str,
    scopes: list[str] | None = None,
    expires_at: datetime | None = None,
) -> tuple[APIKey, str]:
    """Create an API key and return its record and one-time plaintext value."""

    plain_key = generate_api_key()

    record = APIKey(
        organization_id=organization_id,
        name=name,
        key_prefix=plain_key[:API_KEY_LOOKUP_LENGTH],
        key_hash=hash_api_key(plain_key),
        scopes=scopes if scopes is not None else [],
        expires_at=expires_at,
    )

    db.add(record)
    db.flush()

    return record, plain_key
