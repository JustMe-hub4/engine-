"""HTTP endpoints for HL7v2 to FHIR interoperability."""

from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.api.dependencies.auth import require_scope
from app.interoperability.hl7_mapper import (
    HL7MappingError,
    map_adt_a01_to_fhir,
)
from app.interoperability.hl7_parser import (
    EmptyMessageError,
    HL7ParseError,
    MalformedHL7MessageError,
    MessageTooLargeError,
    UnsupportedHL7MessageTypeError,
    UnsupportedHL7VersionError,
    parse_hl7_message,
)
from app.persistence.models import APIKey

router = APIRouter(prefix="/api/v1/interop", tags=["Interoperability"])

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
        500: {"description": "Internal server error"},
    },
)
async def convert_adt_a01(
    request: Request,
    api_key: Annotated[APIKey, Depends(require_scope("interop:write"))],
) -> JSONResponse:
    """Parse an HL7 ADT^A01 message and return a FHIR R4 Bundle."""

    content_type = request.headers.get("content-type", "")
    media_type = content_type.split(";", maxsplit=1)[0].strip().lower()

    if media_type not in SUPPORTED_CONTENT_TYPES:
        return operation_outcome(
            415,
            "Content-Type must be text/plain or application/hl7-v2.",
            "not-supported",
        )

    content_length = request.headers.get("content-length")

    if content_length:
        try:
            declared_length = int(content_length)
        except ValueError:
            return operation_outcome(
                400,
                "Invalid Content-Length header.",
                "invalid",
            )

        if declared_length < 0:
            return operation_outcome(
                400,
                "Invalid Content-Length header.",
                "invalid",
            )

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

        bundle = {
            "resourceType": "Bundle",
            "type": "collection",
            "entry": [
                {
                    "fullUrl": f"urn:uuid:{uuid4()}",
                    "resource": patient,
                },
                {
                    "fullUrl": f"urn:uuid:{uuid4()}",
                    "resource": encounter,
                },
            ],
        }

        return JSONResponse(
            status_code=200,
            content=bundle,
            media_type="application/fhir+json",
        )

    except MessageTooLargeError as exc:
        return operation_outcome(413, str(exc), "too-costly")

    except (EmptyMessageError, MalformedHL7MessageError, UnicodeDecodeError):
        return operation_outcome(
            400,
            "The request does not contain a valid UTF-8 HL7 message.",
            "invalid",
        )

    except UnsupportedHL7VersionError:
        return operation_outcome(
            422,
            "The HL7 version is not supported. Supported version: 2.5.1.",
            "not-supported",
        )

    except UnsupportedHL7MessageTypeError:
        return operation_outcome(
            422,
            "The HL7 message type is not supported. Supported type: ADT^A01.",
            "not-supported",
        )

    except (HL7ParseError, HL7MappingError) as exc:
        return operation_outcome(
            422,
            str(exc),
            "processing",
        )

    except Exception:
        # Never expose internal exceptions or clinical message contents.
        return operation_outcome(
            500,
            "An internal error occurred while processing the HL7 message.",
            "exception",
        )
