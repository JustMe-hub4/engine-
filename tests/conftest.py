"""Isolated PostgreSQL fixtures for integration tests."""

from collections.abc import Generator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.database import get_db
from app.main import app
from app.persistence.models import Organization
from app.security.api_keys import create_api_key

TEST_DATABASE_NAME = "fhir_interop_test"

database_url = make_url(settings.database_url.get_secret_value())

if database_url.database != "fhir_interop":
    raise RuntimeError(
        "Refusing to run integration tests: expected the configured "
        "development database to be 'fhir_interop'."
    )

database_url = database_url.set(database=TEST_DATABASE_NAME)

test_engine = create_engine(
    database_url,
    pool_pre_ping=True,
)

TestingSessionLocal = sessionmaker(
    bind=test_engine,
    expire_on_commit=False,
    join_transaction_mode="create_savepoint",
)


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Provide a session isolated by an outer rollback transaction."""

    connection = test_engine.connect()
    transaction = connection.begin()
    session = TestingSessionLocal(bind=connection)

    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def client(db_session: Session) -> Generator[TestClient, None, None]:
    """Provide a test client using the isolated database session."""

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def independent_db_access():
    """Provide independent database sessions for concurrent HTTP requests."""

    def override_get_db():
        database = TestingSessionLocal()
        try:
            yield database
        finally:
            database.close()

    app.dependency_overrides[get_db] = override_get_db

    try:
        yield TestingSessionLocal
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def api_key_factory(db_session: Session):
    """Create temporary organizations and API keys for authentication tests."""

    def factory(
        scopes: list[str] | None = None,
        *,
        revoked: bool = False,
        expired: bool = False,
        inactive_organization: bool = False,
        credits_remaining: int = 10,
    ) -> tuple[str, object, Organization]:

        organization = Organization(
            name="Integration Test Organization",
            is_active=not inactive_organization,
            credits_remaining=credits_remaining,
        )
        db_session.add(organization)
        db_session.flush()

        expires_at = datetime.now(UTC) - timedelta(days=1) if expired else None

        record, plain_key = create_api_key(
            db_session,
            organization.id,
            name="Integration Test Key",
            scopes=scopes if scopes is not None else ["interop:write"],
            expires_at=expires_at,
        )

        if revoked:
            record.revoked_at = datetime.now(UTC)

        db_session.commit()

        return plain_key, record, organization

    return factory


@pytest.fixture
def valid_api_key(api_key_factory) -> str:
    """Provide a valid API key with interop:write permission."""

    plain_key, _, _ = api_key_factory()
    return plain_key


@pytest.fixture
def auth_headers(valid_api_key: str) -> dict[str, str]:
    """Provide authorization headers for a valid API key."""

    return {"Authorization": f"Bearer {valid_api_key}"}
