"""Database-backed API-key authentication and authorization."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.persistence.models import APIKey, Organization
from app.security.api_keys import API_KEY_LOOKUP_LENGTH, verify_api_key

bearer_scheme = HTTPBearer(auto_error=False)


class APIAuthError(Exception):
    """Authentication or authorization failure."""

    def __init__(self, status_code: int, message: str, issue_code: str) -> None:
        self.status_code = status_code
        self.message = message
        self.issue_code = issue_code


def get_current_api_key(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
    db: Annotated[Session, Depends(get_db)],
) -> APIKey:
    """Authenticate a bearer token against the API-key database."""

    if credentials is None:
        raise APIAuthError(401, "A valid Bearer token is required.", "login")

    plain_key = credentials.credentials

    if not plain_key.startswith("fhir_live_"):
        raise APIAuthError(401, "Invalid API key.", "login")

    prefix = plain_key[:API_KEY_LOOKUP_LENGTH]

    records = db.execute(
        select(APIKey, Organization.is_active)
        .join(Organization, Organization.id == APIKey.organization_id)
        .where(APIKey.key_prefix == prefix)
    ).all()

    matched_record = None
    organization_is_active = False

    for record, is_active in records:
        if verify_api_key(plain_key, record.key_hash):
            matched_record = record
            organization_is_active = is_active
            break

    if matched_record is None:
        raise APIAuthError(401, "Invalid API key.", "login")

    now = datetime.now(UTC)

    if matched_record.revoked_at is not None:
        raise APIAuthError(401, "API key has been revoked.", "login")

    if matched_record.expires_at is not None and matched_record.expires_at <= now:
        raise APIAuthError(401, "API key has expired.", "login")

    if not organization_is_active:
        raise APIAuthError(401, "Organization account is inactive.", "login")

    return matched_record


def require_scope(required_scope: str):
    """Build a dependency that enforces a required API-key scope."""

    def scope_dependency(
        api_key: Annotated[APIKey, Depends(get_current_api_key)],
        db: Annotated[Session, Depends(get_db)],
    ) -> APIKey:
        if required_scope not in api_key.scopes:
            raise APIAuthError(
                403,
                f"The API key does not have the required scope: {required_scope}.",
                "forbidden",
            )

        api_key.last_used_at = datetime.now(UTC)
        db.commit()

        return api_key

    return scope_dependency
