# FHIR Interop Engine

FHIR Interop Engine is a FastAPI service that converts one supported HL7 v2
message into FHIR R4 resources. The current product scope is limited to
**HL7 v2.5.1 ADT^A01** admission messages. It parses the message and returns a
FHIR `Bundle` containing a `Patient` resource and an `Encounter` resource.

Use synthetic data for demonstrations and integration testing. The service is
not HIPAA-certified and must not be treated as a production clinical system
without a separate compliance, security, and operational assessment.

## Supported Scope

The implemented conversion is:

- HL7 version: `2.5.1`
- Trigger: `ADT^A01^ADT_A01`
- FHIR release: R4
- Output: FHIR `Bundle` of type `collection`
- Patient mapping: identifiers, human name, address, birth date, and administrative gender
- Encounter mapping: status, patient class, subject identifier, identifier,
  attending participant, location, and admission period where source fields
  are present

Only HL7 v2.5.1 ADT^A01 is supported. Other HL7 versions, trigger events,
segments, resources, and message workflows are unsupported.

## API Endpoint

### Convert an admission message

```text
POST /api/v1/interop/hl7v2/adt-a01
```

The service accepts request bodies containing no more than 1 MiB (1,048,576
bytes).

## Authentication

Send a database-provisioned API key as an HTTP Bearer token:

```text
Authorization: Bearer fhir_live_<key>
```

The key must have the `interop:write` scope. Missing, invalid, revoked,
expired, inactive-organization, and insufficient-scope credentials are rejected.

## Required Headers

| Header | Requirement |
| --- | --- |
| `Authorization` | Required. Bearer API key. |
| `Content-Type` | Required. `text/plain` or `application/hl7-v2`. |
| `Idempotency-Key` | Required. A non-empty key of at most 255 characters. |

The `Idempotency-Key` is required for every conversion request, including
retries. Use a unique key for a new logical conversion and reuse the same key
only when retrying the identical request body.

## Request Format

The body is a UTF-8 HL7 v2.5.1 ADT^A01 message. The application requires
`MSH`, `EVN`, `PID`, and `PV1` segments in the supported order.

Synthetic example:

```hl7
MSH|^~\&|SENDING_APP|SENDING_FAC|RECEIVING_APP|RECEIVING_FAC|202612200955||ADT^A01^ADT_A01|MSG00001|P|2.5.1
EVN|A01|20261220
PID|1||12345^^^HOSP^MR||DOE^JANE||19900101|F
PV1|1|I|WARD^101^1
```

Example with `curl`:

```bash
curl --fail-with-body \
  --request POST \
  --header "Authorization: Bearer fhir_live_<replace-with-key>" \
  --header "Content-Type: text/plain" \
  --header "Idempotency-Key: demo-admission-001" \
  --data-binary @examples/adt-a01.hl7 \
  http://127.0.0.1:8000/api/v1/interop/hl7v2/adt-a01
```

Do not use real patient data in shared examples, logs, demonstrations, or
external integration tests.

## Successful Response

A successful conversion returns HTTP `200` with
`Content-Type: application/fhir+json`.

The response is a FHIR R4 `Bundle`:

```json
{
  "resourceType": "Bundle",
  "type": "collection",
  "entry": [
    {
      "fullUrl": "urn:uuid:<generated-uuid>",
      "resource": {
        "resourceType": "Patient"
      }
    },
    {
      "fullUrl": "urn:uuid:<generated-uuid>",
      "resource": {
        "resourceType": "Encounter"
      }
    }
  ]
}
```

The Patient and Encounter are returned in collection entries. The generated
`urn:uuid` full URLs are not persisted. Based on the synthetic example, the
Patient contains the MRN `12345`, name `DOE JANE`, birth date `1990-01-01`,
and female administrative gender. The Encounter is `in-progress`, uses the
inpatient class code `IMP`, references the Patient identifier, includes the
location display `WARD, 101, 1`, and includes an admission period start derived
from `EVN-2` or `PV1-44`.

## Credit Accounting

Pilot credits are operator-provisioned. The account is organization-based:
credits are shared by all API keys belonging to the organization.

- A successful conversion deducts one credit.
- A failed conversion does not deduct a credit.
- A repeated identical idempotent request does not deduct another credit.
- HTTP `402` is returned when the organization has fewer than one credit.
- A `402` response leaves the organization balance at zero or unchanged
  exhausted balance.

Self-service billing, payment collection, credit purchase, and subscription
management are not available.

## Idempotency Behaviour

The service records successful conversion outcomes in an idempotency table,
scoped by organization and `Idempotency-Key`.

- The request body is hashed as sent.
- Reusing the key with the same body returns the originally recorded HTTP
  `200` response and does not charge another credit.
- Reusing the key with a different body returns HTTP `409 Conflict` and does
  not charge another credit.
- Concurrent retries with the same key and body charge once.
- Missing or invalid keys do not create an idempotency record or deduct credit.

Idempotency protects organization-scoped API retries; it is not an access
control mechanism. Keys should be sufficiently unique and managed by the caller.

## HTTP Error Codes

All conversion and authentication failures are returned as FHIR R4
`OperationOutcome` JSON.

| Status | Meaning |
| --- | --- |
| `400 Bad Request` | Missing/invalid `Idempotency-Key`, invalid `Content-Length`, malformed HL7 input, or invalid UTF-8. |
| `401 Unauthorized` | Missing, invalid, revoked, expired, or inactive-account API key. |
| `403 Forbidden` | API key lacks `interop:write`. |
| `402 Payment Required` | Organization has no credits available. |
| `409 Conflict` | Idempotency key was already used with a different request body. |
| `413 Payload Too Large` | Request body exceeds 1 MiB or streaming limit. |
| `415 Unsupported Media Type` | `Content-Type` is neither `text/plain` nor `application/hl7-v2`. |
| `422 Unprocessable Entity` | HL7 version, message type, parsing profile, or mapping is unsupported or invalid. |
| `500 Internal Server Error` | An unclassified server-side processing error occurred. |
| `503 Service Unavailable` | Readiness check cannot reach PostgreSQL. |

## Health and Readiness

```text
GET /health
GET /ready
```

`GET /health` is an application liveness response:

- `200 {"status":"ok"}`

`GET /ready` checks the database connection:

- `200 {"status":"ready"}`
- `503 {"status":"unavailable"}`

The Render deployment configuration uses `/ready` as its health check path.

## Local Development

Requirements:

- Python 3.12
- Docker and Docker Compose
- PostgreSQL 17 for the local Compose service

From the repository root:

```bash
test -f .env || cp .env.example .env
```

Edit `.env` before proceeding. Set a strong PostgreSQL password and a unique
`API_KEY_PEPPER` of at least 32 characters. Ensure `DATABASE_URL` uses the
same PostgreSQL password and the correct local port.

Start PostgreSQL:

```bash
docker compose up -d postgres
```

Use the existing virtual environment:

```bash
source .venv/bin/activate
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Interactive API documentation is available at `/docs` only when running the
application.

Stop the local database with:

```bash
docker compose down
```

The Compose volume is retained by `docker compose down`. Deleting it is a data
destruction operation and is outside normal development setup.

## Validation

The master demo validation script uses the existing `.venv`:

```bash
./scripts/validate_demo.sh
```

It checks the synthetic fixture and mapping, provisioning CLI help, Ruff lint
and formatting, the automated test suite, and Git whitespace. It does not
modify the database or provision an organization or API key.

Run targeted checks separately when needed:

```bash
source .venv/bin/activate
ruff check app tests
ruff format --check .
pytest -q
git diff --check
```

## Operator-Only Demo Provisioning

Provisioning a demo organization and API key modifies the configured database.
It is restricted to authorized operators and requires a confirmed environment
with valid migrations.

Never run this command against a database until explicitly authorized. Never
commit or publish the printed plaintext API key.

```bash
source .venv/bin/activate
python scripts/provision_demo.py \
  --organization "Synthetic Demo" \
  --credits 10 \
  --confirm
```

Credits must be between 1 and 100. The command prints the organization ID,
credit balance, and one-time plaintext API key. The plaintext key cannot be
retrieved later. Pilot credits are operator-provisioned; there is no self-service
billing path.

## Render Deployment

The repository includes `render.yaml` for a Python web service and PostgreSQL
database. Before deployment, a human operator must:

1. Confirm the repository branch and reviewed configuration.
2. Create or select the Render infrastructure explicitly.
3. Confirm the PostgreSQL database and web service plan and region.
4. Supply and protect `DATABASE_URL` and `API_KEY_PEPPER`.
5. Use a strong `API_KEY_PEPPER` of at least 32 characters.
6. Run the migration through the configured pre-deploy command.
7. Verify `/health` and `/ready` after deployment.
8. Provision a pilot organization and API key only through an authorized
   operator process.

The checked-in Render configuration defines:

- Python `3.12.3`
- `pip install .` build command
- `alembic upgrade head` pre-deploy command
- Uvicorn start command on `$PORT`
- `/ready` health check
- PostgreSQL 17 database

Deployment and infrastructure creation require explicit approval. This README
does not perform or authorize those operations.

## Security and Unsupported Functionality

Security limitations and unsupported capabilities include:

- The product is not HIPAA-certified.
- Synthetic data should be used for demonstrations and external testing.
- There is no self-service organization, API-key, or credit provisioning.
- There is no self-service billing, payment processing, credit purchase, or
  subscription management.
- Only HL7 v2.5.1 ADT^A01 is accepted.
- No other HL7 versions or ADT trigger events are implemented.
- FHIR output is limited to `Patient` and `Encounter` resources in a
  collection `Bundle`.
- The service does not persist converted FHIR resources to a FHIR repository.
- The service does not forward, receive, or route messages to an EHR or
  another external clinical system.
- The service does not implement OAuth/OpenID Connect, a user login system,
  SAML, or multifactor authentication.
- API authentication is database-backed bearer API-key authentication.
- API keys and secrets must be managed outside source control.
- TLS termination, network controls, encryption, monitoring, retention,
  incident response, and backup policies are deployment/operator
  responsibilities rather than complete application guarantees.
- Compliance with HIPAA or other healthcare regulations requires appropriate
  legal, security, technical, and contractual controls beyond this software.
