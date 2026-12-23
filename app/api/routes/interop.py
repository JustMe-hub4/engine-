"""HTTP endpoints for HL7v2 to FHIR interoperability."""

import hashlib
import logging
from typing import Annotated
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_scope
from app.core.database import get_db
from app.interoperability.hl7_mapper import (
    HL7MappingError,
    map_adt_a01_to_fhir,
)
from app.interoperability.hl7_parser import (
    EmptyMessageError,
    HL7ParseError,
    InvalidSegmentOrderError,
    MalformedHL7MessageError,
    MessageTooLargeError,
    MissingRequiredFieldError,
    MissingRequiredSegmentError,
    UnsupportedHL7MessageTypeError,
    UnsupportedHL7VersionError,
    parse_hl7_message,
)
from app.persistence.models import APIKey, IdempotencyRecord, Organization

router = APIRouter(prefix="/api/v1/interop", tags=["Interoperability"])
logger = logging.getLogger(__name__)

MAX_REQUEST_BYTES = 1_048_576
SUPPORTED_CONTENT_TYPES = {"text/plain", "application/hl7-v2"}


def operation_outcome(
    status_code: int,
    message: str,
    issue_code: str,
) -> JSONResponse:
    """Return a FHIR R4 OperationOutcome response."""

    payload = {
        "resourceType": "OperationOutcome",
        "issue": [
            {
                "severity": "error",
                "code": issue_code,
                "diagnostics": message,
            }
        ],
    }

    return JSONResponse(
        status_code=status_code,
        content=payload,
        media_type="application/fhir+json",
    )


async def read_limited_body(request: Request) -> bytes:
    """Read a request body without exceeding the configured size limit."""

    body = bytearray()

    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_REQUEST_BYTES:
            raise MessageTooLargeError(f"HL7 message exceeds the {MAX_REQUEST_BYTES}-byte limit.")

        body.extend(chunk)

    return bytes(body)


@router.post(
    "/hl7v2/adt-a01",
    summary="Convert HL7 v2.5.1 ADT^A01 to FHIR R4",
    responses={
        400: {"description": "Malformed HL7 message"},
        413: {"description": "Request body exceeds the size limit"},
        415: {"description": "Unsupported content type"},
        422: {"description": "Unsupported message or mapping failure"},
        401: {"description": "Missing or invalid API key"},
        403: {"description": "Insufficient API-key scope"},
        402: {"description": "Insufficient organization credits"},
        500: {"description": "Internal server error"},
    },
)
async def convert_adt_a01(
    request: Request,
    api_key: Annotated[APIKey, Depends(require_scope("interop:write"))],
    db: Annotated[Session, Depends(get_db)],
) -> JSONResponse:
    """Parse an HL7 ADT^A01 message and return a retry-safe FHIR R4 Bundle."""

    content_type = request.headers.get("content-type", "")
    media_type = content_type.split(";", maxsplit=1)[0].strip().lower()

    if media_type not in SUPPORTED_CONTENT_TYPES:
        return operation_outcome(
            415,
            "Content-Type must be text/plain or application/hl7-v2.",
            "not-supported",
        )

    idempotency_key = request.headers.get("idempotency-key", "").strip()

    if not idempotency_key or len(idempotency_key) > 255:
        return operation_outcome(
            400,
            "A non-empty Idempotency-Key header of at most 255 characters is required.",
            "required",
        )

    content_length = request.headers.get("content-length")

    if content_length:
        try:
            declared_length = int(content_length)
        except ValueError:
            return operation_outcome(400, "Invalid Content-Length header.", "invalid")

        if declared_length < 0:
            return operation_outcome(400, "Invalid Content-Length header.", "invalid")

        if declared_length > MAX_REQUEST_BYTES:
            return operation_outcome(
                413,
                f"HL7 message exceeds the {MAX_REQUEST_BYTES}-byte limit.",
                "too-costly",
            )

    try:
        body = await read_limited_body(request)
        raw_message = body.decode("utf-8")

        parsed_message = parse_hl7_message(
            raw_message,
            max_message_bytes=MAX_REQUEST_BYTES,
        )
        patient, encounter = map_adt_a01_to_fhir(parsed_message)

        request_hash = hashlib.sha256(body).hexdigest()

        patient_full_url = uuid5(
            NAMESPACE_URL,
            f"fhir-interop:{api_key.organization_id}:{idempotency_key}:Patient",
        )
        encounter_full_url = uuid5(
            NAMESPACE_URL,
            f"fhir-interop:{api_key.organization_id}:{idempotency_key}:Encounter",
        )

        bundle = {
            "resourceType": "Bundle",
            "type": "collection",
            "entry": [
                {
                    "fullUrl": f"urn:uuid:{patient_full_url}",
                    "resource": patient,
                },
                {
                    "fullUrl": f"urn:uuid:{encounter_full_url}",
                    "resource": encounter,
                },
            ],
        }

        statement = (
            insert(IdempotencyRecord)
            .values(
                organization_id=api_key.organization_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                response_status=200,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    IdempotencyRecord.organization_id,
                    IdempotencyRecord.idempotency_key,
                ]
            )
            .returning(IdempotencyRecord.id)
        )

        inserted_id = db.execute(statement).scalar_one_or_none()

        if inserted_id is None:
            existing = db.execute(
                select(IdempotencyRecord)
                .where(
                    IdempotencyRecord.organization_id == api_key.organization_id,
                    IdempotencyRecord.idempotency_key == idempotency_key,
                )
                .with_for_update()
            ).scalar_one()

            if existing.request_hash != request_hash:
                db.rollback()
                return operation_outcome(
                    409,
                    "This Idempotency-Key was already used with a different request body.",
                    "conflict",
                )

            db.commit()

            return JSONResponse(
                status_code=existing.response_status,
                content=bundle,
                media_type="application/fhir+json",
            )

        deduction = db.execute(
            update(Organization)
            .where(
                Organization.id == api_key.organization_id,
                Organization.credits_remaining >= 1,
            )
            .values(
                credits_remaining=Organization.credits_remaining - 1,
            )
            .returning(Organization.credits_remaining)
        )

        remaining_credits = deduction.scalar_one_or_none()

        if remaining_credits is None:
            db.rollback()
            return operation_outcome(
                402,
                "The organization has insufficient credits to perform this conversion.",
                "business-rule",
            )

        db.commit()

        return JSONResponse(
            status_code=200,
            content=bundle,
            media_type="application/fhir+json",
        )

    except MessageTooLargeError as exc:
        db.rollback()
        return operation_outcome(413, str(exc), "too-costly")

    except (EmptyMessageError, MalformedHL7MessageError, UnicodeDecodeError):
        db.rollback()
        return operation_outcome(
            400,
            "The request does not contain a valid UTF-8 HL7 message.",
            "invalid",
        )

    except UnsupportedHL7VersionError:
        db.rollback()
        return operation_outcome(
            422,
            "The HL7 version is not supported. Supported version: 2.5.1.",
            "not-supported",
        )

    except UnsupportedHL7MessageTypeError:
        db.rollback()
        return operation_outcome(
            422,
            "The HL7 message type is not supported. Supported type: ADT^A01.",
            "not-supported",
        )

    except MissingRequiredFieldError:
        db.rollback()
        return operation_outcome(
            422,
            "A required HL7 field is missing or empty.",
            "required",
        )

    except MissingRequiredSegmentError:
        db.rollback()
        return operation_outcome(
            422,
            "A required HL7 segment is missing.",
            "required",
        )

    except InvalidSegmentOrderError:
        db.rollback()
        return operation_outcome(
            422,
            "The required HL7 segments are not in the supported order.",
            "structure",
        )

    except HL7MappingError:
        db.rollback()
        return operation_outcome(
            422,
            "One or more HL7 values cannot be represented in the supported FHIR profile.",
            "value",
        )

    except HL7ParseError:
        db.rollback()
        return operation_outcome(
            422,
            "The HL7 message does not conform to the supported message profile.",
            "invalid",
        )

    except Exception as exc:
        request_id = uuid4().hex
        logger.error(
            "Unexpected HL7 conversion failure: request_id=%s exception_type=%s",
            request_id,
            type(exc).__name__,
        )
        db.rollback()
        # Never expose internal exceptions or clinical message contents.
        response = operation_outcome(
            500,
            "An internal error occurred while processing the HL7 message.",
            "exception",
        )
        response.headers["X-Request-ID"] = request_id
        return response
