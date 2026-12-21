"""HTTP integration tests for the interoperability API."""

from fastapi.testclient import TestClient

VALID_ADT_A01 = (
    "MSH|^~\\&|SENDING_APP|SENDING_FAC|"
    "RECEIVING_APP|RECEIVING_FAC|202612200955||"
    "ADT^A01^ADT_A01|MSG00001|P|2.5.1\r"
    "EVN|A01|202612200955\r"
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
        headers={**auth_headers, "Content-Type": "text/plain"},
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
        headers={**auth_headers, "Content-Type": "application/hl7-v2"},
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
        headers={**auth_headers, "Content-Type": "text/plain"},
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
        headers={**auth_headers, "Content-Type": "text/plain"},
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
        headers={**auth_headers, "Content-Type": "text/plain"},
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
        headers={**auth_headers, "Content-Type": "text/plain"},
    )

    assert response.status_code == 422
    assert response.json()["issue"][0]["code"] == "not-supported"


def test_rejects_missing_api_key(client: TestClient):
    response = client.post(
        ENDPOINT,
        content=VALID_ADT_A01,
        headers={"Content-Type": "text/plain"},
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
        },
    )

    assert response.status_code == 200
    assert record.last_used_at is not None
    db_session.refresh(record)
    assert record.last_used_at is not None
