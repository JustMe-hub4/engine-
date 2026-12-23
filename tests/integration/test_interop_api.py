"""HTTP integration tests for the interoperability API."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_db
from app.main import app
from app.persistence.models import IdempotencyRecord, Organization
from app.security.api_keys import create_api_key

VALID_ADT_A01 = (
    "MSH|^~\\&|SENDING_APP|SENDING_FAC|"
    "RECEIVING_APP|RECEIVING_FAC|202612200955||"
    "ADT^A01^ADT_A01|MSG00001|P|2.5.1\r"
    "EVN|A01|20261220\r"
    "PID|1||12345^^^HOSP^MR||DOE^JANE||19900101|F\r"
    "PV1|1|I|WARD^101^1\r"
)

ENDPOINT = "/api/v1/interop/hl7v2/adt-a01"


def test_health_endpoint(client: TestClient):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_successful_adt_a01_conversion(
    client: TestClient,
    auth_headers: dict[str, str],
):
    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            **auth_headers,
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/fhir+json")

    result = response.json()

    assert result["resourceType"] == "Bundle"
    assert result["type"] == "collection"
    assert len(result["entry"]) == 2

    full_urls = [entry["fullUrl"] for entry in result["entry"]]
    assert len(set(full_urls)) == 2
    assert all(url.startswith("urn:uuid:") for url in full_urls)

    patient, encounter = [entry["resource"] for entry in result["entry"]]

    assert patient["resourceType"] == "Patient"
    assert patient["name"][0]["family"] == "DOE"

    assert encounter["resourceType"] == "Encounter"
    assert encounter["status"] == "in-progress"


def test_accepts_hl7_mime_type(
    client: TestClient,
    auth_headers: dict[str, str],
):
    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            **auth_headers,
            "Content-Type": "application/hl7-v2",
            "Idempotency-Key": "integration-mime",
        },
    )

    assert response.status_code == 200


def test_rejects_unsupported_content_type(
    client: TestClient,
    auth_headers: dict[str, str],
):
    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={**auth_headers, "Content-Type": "application/json"},
    )

    assert response.status_code == 415
    assert response.json()["resourceType"] == "OperationOutcome"


def test_rejects_empty_message(
    client: TestClient,
    auth_headers: dict[str, str],
):
    response = client.post(
        ENDPOINT,
        content="",
        headers={
            **auth_headers,
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    assert response.status_code == 400
    assert response.json()["resourceType"] == "OperationOutcome"


def test_rejects_malformed_message(
    client: TestClient,
    auth_headers: dict[str, str],
):
    response = client.post(
        ENDPOINT,
        content="NOT_AN_HL7_MESSAGE",
        headers={
            **auth_headers,
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    assert response.status_code == 400
    assert response.json()["issue"][0]["code"] == "invalid"


def test_rejects_oversized_request(
    client: TestClient,
    auth_headers: dict[str, str],
):
    response = client.post(
        ENDPOINT,
        content="X" * 1_048_577,
        headers={
            **auth_headers,
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    assert response.status_code == 413
    assert response.json()["resourceType"] == "OperationOutcome"


def test_rejects_unsupported_hl7_version(
    client: TestClient,
    auth_headers: dict[str, str],
):
    unsupported_message = VALID_ADT_A01.replace(
        "|2.5.1\r",
        "|2.6\r",
    )

    response = client.post(
        ENDPOINT,
        content=unsupported_message,
        headers={
            **auth_headers,
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    assert response.status_code == 422
    assert response.json()["issue"][0]["code"] == "not-supported"


def test_rejects_missing_api_key(client: TestClient):
    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={"Content-Type": "text/plain", "Idempotency-Key": "integration-request"},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["resourceType"] == "OperationOutcome"


def test_rejects_invalid_api_key(client: TestClient):
    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            "Authorization": "Bearer fhir_live_invalid_key",
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    assert response.status_code == 401


def test_rejects_insufficient_scope(
    client: TestClient,
    db_session,
    api_key_factory,
):
    key, record, _ = api_key_factory(scopes=["interop:read"])

    assert record.last_used_at is None

    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    assert response.status_code == 403
    assert response.json()["resourceType"] == "OperationOutcome"

    db_session.refresh(record)
    assert record.last_used_at is None


def test_rejects_revoked_api_key(
    client: TestClient,
    api_key_factory,
):
    key, _, _ = api_key_factory(revoked=True)

    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    assert response.status_code == 401


def test_rejects_expired_api_key(
    client: TestClient,
    api_key_factory,
):
    key, _, _ = api_key_factory(expired=True)

    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    assert response.status_code == 401


def test_rejects_inactive_organization(
    client: TestClient,
    api_key_factory,
):
    key, _, _ = api_key_factory(inactive_organization=True)

    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    assert response.status_code == 401


def test_updates_last_used_at(
    client: TestClient,
    db_session,
    api_key_factory,
):
    key, record, _ = api_key_factory()

    assert record.last_used_at is None

    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    assert response.status_code == 200
    assert record.last_used_at is not None
    db_session.refresh(record)
    assert record.last_used_at is not None


def test_successful_conversion_deducts_one_credit(
    client: TestClient,
    db_session,
    api_key_factory,
):
    key, _, organization = api_key_factory(credits_remaining=3)

    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    db_session.refresh(organization)

    assert response.status_code == 200
    assert organization.credits_remaining == 2


def test_conversion_rejected_when_organization_has_no_credits(
    client: TestClient,
    db_session,
    api_key_factory,
):
    key, _, organization = api_key_factory(credits_remaining=0)

    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    db_session.refresh(organization)

    assert response.status_code == 402
    assert response.json()["resourceType"] == "OperationOutcome"
    assert organization.credits_remaining == 0
    assert (
        db_session.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.organization_id == organization.id,
                IdempotencyRecord.idempotency_key == "integration-request",
            )
        )
        is None
    )


def test_failed_conversion_does_not_deduct_credit(
    client: TestClient,
    db_session,
    api_key_factory,
):
    key, _, organization = api_key_factory(credits_remaining=3)

    response = client.post(
        ENDPOINT,
        content="NOT_AN_HL7_MESSAGE",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    db_session.refresh(organization)

    assert response.status_code == 400
    assert organization.credits_remaining == 3
    assert (
        db_session.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.organization_id == organization.id,
                IdempotencyRecord.idempotency_key == "integration-request",
            )
        )
        is None
    )

    retry = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    db_session.refresh(organization)
    assert retry.status_code == 200
    assert organization.credits_remaining == 2


def test_credits_are_shared_across_organization_api_keys(
    client: TestClient,
    db_session,
    api_key_factory,
):
    first_key, _, organization = api_key_factory(credits_remaining=2)

    _, second_key = create_api_key(
        db_session,
        organization.id,
        name="Second Integration Test Key",
        scopes=["interop:write"],
    )
    db_session.commit()

    for index, key in enumerate((first_key, second_key)):
        response = client.post(
            ENDPOINT,
            content=VALID_ADT_A01,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "text/plain",
                "Idempotency-Key": f"shared-credit-{index}",
            },
        )
        assert response.status_code == 200

    db_session.refresh(organization)
    assert organization.credits_remaining == 0

    exhausted_response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            "Authorization": f"Bearer {first_key}",
            "Content-Type": "text/plain",
            "Idempotency-Key": "integration-request",
        },
    )

    db_session.refresh(organization)

    assert exhausted_response.status_code == 402
    assert organization.credits_remaining == 0


def test_missing_idempotency_key_does_not_deduct_credit(
    client: TestClient,
    db_session,
    api_key_factory,
):
    key, _, organization = api_key_factory(credits_remaining=3)

    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "text/plain",
        },
    )

    db_session.refresh(organization)
    assert response.status_code == 400
    assert response.json()["issue"][0]["code"] == "required"
    assert organization.credits_remaining == 3


def test_idempotent_retry_returns_original_response_without_extra_charge(
    client: TestClient,
    db_session,
    api_key_factory,
):
    key, _, organization = api_key_factory(credits_remaining=3)
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "text/plain",
        "Idempotency-Key": "retry-same-request",
    }

    first = client.post(ENDPOINT, content=VALID_ADT_A01, headers=headers)
    retry = client.post(ENDPOINT, content=VALID_ADT_A01, headers=headers)

    db_session.refresh(organization)
    assert first.status_code == 200
    assert retry.status_code == 200
    assert retry.json() == first.json()
    assert [entry["fullUrl"] for entry in retry.json()["entry"]] == [
        entry["fullUrl"] for entry in first.json()["entry"]
    ]
    assert organization.credits_remaining == 2

    record = db_session.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.organization_id == organization.id,
            IdempotencyRecord.idempotency_key == "retry-same-request",
        )
    )
    assert record is not None
    assert not hasattr(record, "response_body")


def test_reusing_idempotency_key_with_different_body_returns_conflict(
    client: TestClient,
    db_session,
    api_key_factory,
):
    key, _, organization = api_key_factory(credits_remaining=3)
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "text/plain",
        "Idempotency-Key": "conflicting-request",
    }
    different_message = VALID_ADT_A01.replace("DOE^JANE", "DOE^JANET")

    first = client.post(ENDPOINT, content=VALID_ADT_A01, headers=headers)
    conflict = client.post(ENDPOINT, content=different_message, headers=headers)

    db_session.refresh(organization)
    assert first.status_code == 200
    assert conflict.status_code == 409
    assert conflict.json()["issue"][0]["code"] == "conflict"
    assert organization.credits_remaining == 2


def test_concurrent_idempotent_requests_charge_once(independent_db_access):
    """Concurrent identical requests must create one record and charge once."""

    session_factory = independent_db_access
    setup_db = session_factory()

    try:
        organization = Organization(
            name="Concurrent Integration Test",
            credits_remaining=3,
        )
        setup_db.add(organization)
        setup_db.flush()

        _, plain_key = create_api_key(
            setup_db,
            organization.id,
            name="Concurrent Integration Key",
            scopes=["interop:write"],
        )
        organization_id = organization.id
        setup_db.commit()
    finally:
        setup_db.close()

    barrier = Barrier(2)

    def send_request():
        with TestClient(app) as concurrent_client:
            barrier.wait(timeout=15)
            return concurrent_client.post(
                ENDPOINT,
                content=VALID_ADT_A01,
                headers={
                    "Authorization": f"Bearer {plain_key}",
                    "Content-Type": "text/plain",
                    "Idempotency-Key": "concurrent-identical-request",
                },
            )

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(send_request) for _ in range(2)]
            responses = [future.result(timeout=30) for future in futures]

        assert [response.status_code for response in responses] == [200, 200]
        assert responses[0].json() == responses[1].json()
        assert [entry["fullUrl"] for entry in responses[0].json()["entry"]] == [
            entry["fullUrl"] for entry in responses[1].json()["entry"]
        ]

        verification_db = session_factory()
        try:
            organization = verification_db.get(Organization, organization_id)
            records = verification_db.scalars(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.organization_id == organization_id,
                    IdempotencyRecord.idempotency_key == "concurrent-identical-request",
                )
            ).all()

            assert organization is not None
            assert organization.credits_remaining == 2
            assert len(records) == 1
        finally:
            verification_db.close()
    finally:
        cleanup_db = session_factory()
        try:
            organization = cleanup_db.get(Organization, organization_id)
            if organization is not None:
                cleanup_db.delete(organization)
                cleanup_db.commit()
        finally:
            cleanup_db.close()


@pytest.mark.parametrize(
    ("failure_stage", "exception_name", "expected_status", "expected_code"),
    [
        ("parser", "MissingRequiredFieldError", 422, "required"),
        ("parser", "MissingRequiredSegmentError", 422, "required"),
        ("parser", "InvalidSegmentOrderError", 422, "structure"),
        ("parser", "MalformedHL7MessageError", 400, "invalid"),
        ("mapper", "HL7MappingError", 422, "value"),
    ],
)
def test_validation_errors_return_specific_safe_operation_outcomes(
    client: TestClient,
    auth_headers: dict[str, str],
    monkeypatch,
    failure_stage: str,
    exception_name: str,
    expected_status: int,
    expected_code: str,
):
    import app.api.routes.interop as interop_route
    import app.interoperability.hl7_mapper as hl7_mapper
    import app.interoperability.hl7_parser as hl7_parser

    sentinel = "SENSITIVE-HL7-ERROR-DETAIL"
    exception_type = (
        getattr(hl7_parser, exception_name)
        if failure_stage == "parser"
        else getattr(hl7_mapper, exception_name)
    )

    def fail(*args, **kwargs):
        raise exception_type(sentinel)

    target = "parse_hl7_message" if failure_stage == "parser" else "map_adt_a01_to_fhir"
    monkeypatch.setattr(interop_route, target, fail)

    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            **auth_headers,
            "Content-Type": "text/plain",
            "Idempotency-Key": f"outcome-{failure_stage}-{exception_name}",
        },
    )

    assert response.status_code == expected_status
    assert response.json()["resourceType"] == "OperationOutcome"
    assert response.json()["issue"][0]["code"] == expected_code
    assert response.json()["issue"][0]["diagnostics"]
    assert sentinel not in response.text


def test_readiness_endpoint(client: TestClient):
    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_readiness_returns_503_when_database_unavailable(
    client: TestClient,
    caplog,
):
    original_override = app.dependency_overrides[get_db]

    class UnavailableSession:
        def execute(self, statement):
            raise SQLAlchemyError("simulated database outage")

    def unavailable_db():
        yield UnavailableSession()

    app.dependency_overrides[get_db] = unavailable_db

    try:
        response = client.get("/ready")
    finally:
        app.dependency_overrides[get_db] = original_override

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert response.headers["X-Request-ID"]
    assert "SQLAlchemyError" in caplog.text
    assert "simulated database outage" not in caplog.text


def test_unexpected_conversion_error_is_logged_without_exception_message(
    client: TestClient,
    auth_headers: dict[str, str],
    caplog,
    monkeypatch,
):
    import app.api.routes.interop as interop_route

    sentinel = "PHI-SENTINEL-JANE-DOE"

    def fail_mapping(parsed_message):
        raise RuntimeError(sentinel)

    monkeypatch.setattr(interop_route, "map_adt_a01_to_fhir", fail_mapping)

    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={
            **auth_headers,
            "Content-Type": "text/plain",
            "Idempotency-Key": "unexpected-error-test",
        },
    )

    assert response.status_code == 500
    assert response.headers["X-Request-ID"]
    assert response.json()["resourceType"] == "OperationOutcome"
    assert sentinel not in response.text
    assert sentinel not in caplog.text
    assert "RuntimeError" in caplog.text
