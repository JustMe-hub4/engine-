"""HTTP integration tests for the interoperability API."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

VALID_ADT_A01 = (
    "MSH|^~\\&|SENDING_APP|SENDING_FAC|"
    "RECEIVING_APP|RECEIVING_FAC|202612200955||"
    "ADT^A01^ADT_A01|MSG00001|P|2.5.1\r"
    "EVN|A01|202612200955\r"
    "PID|1||12345^^^HOSP^MR||DOE^JANE||19900101|F\r"
    "PV1|1|I|WARD^101^1\r"
)


def test_health_endpoint():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_successful_adt_a01_conversion():
    response = client.post(
        "/api/v1/interop/hl7v2/adt-a01",
        content=VALID_ADT_A01,
        headers={"Content-Type": "text/plain"},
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


def test_accepts_hl7_mime_type():
    response = client.post(
        "/api/v1/interop/hl7v2/adt-a01",
        content=VALID_ADT_A01,
        headers={"Content-Type": "application/hl7-v2"},
    )

    assert response.status_code == 200


def test_rejects_unsupported_content_type():
    response = client.post(
        "/api/v1/interop/hl7v2/adt-a01",
        content=VALID_ADT_A01,
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 415
    assert response.json()["resourceType"] == "OperationOutcome"


def test_rejects_empty_message():
    response = client.post(
        "/api/v1/interop/hl7v2/adt-a01",
        content="",
        headers={"Content-Type": "text/plain"},
    )

    assert response.status_code == 400
    assert response.json()["resourceType"] == "OperationOutcome"


def test_rejects_malformed_message():
    response = client.post(
        "/api/v1/interop/hl7v2/adt-a01",
        content="NOT_AN_HL7_MESSAGE",
        headers={"Content-Type": "text/plain"},
    )

    assert response.status_code == 400
    assert response.json()["issue"][0]["code"] == "invalid"


def test_rejects_oversized_request():
    response = client.post(
        "/api/v1/interop/hl7v2/adt-a01",
        content="X" * 1_048_577,
        headers={"Content-Type": "text/plain"},
    )

    assert response.status_code == 413
    assert response.json()["resourceType"] == "OperationOutcome"


def test_rejects_unsupported_hl7_version():
    unsupported_message = VALID_ADT_A01.replace(
        "|2.5.1\r",
        "|2.6\r",
    )

    response = client.post(
        "/api/v1/interop/hl7v2/adt-a01",
        content=unsupported_message,
        headers={"Content-Type": "text/plain"},
    )

    assert response.status_code == 422
    assert response.json()["issue"][0]["code"] == "not-supported"
