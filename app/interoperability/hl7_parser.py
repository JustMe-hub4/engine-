"""Strict HL7v2 message parsing and metadata extraction.

This module deliberately does not perform FHIR transformations.
It provides a validated, normalized representation for downstream services.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from hl7apy.consts import VALIDATION_LEVEL
from hl7apy.exceptions import HL7apyException
from hl7apy.parser import parse_message

SUPPORTED_HL7_VERSIONS = frozenset({"2.5.1"})
DEFAULT_MAX_MESSAGE_BYTES = 1_048_576


class HL7ParseError(Exception):
    """Base exception for HL7 parsing failures."""

    code = "hl7_parse_error"


class EmptyMessageError(HL7ParseError):
    code = "empty_message"


class MessageTooLargeError(HL7ParseError):
    code = "message_too_large"


class MalformedHL7MessageError(HL7ParseError):
    code = "malformed_message"


class MissingRequiredFieldError(HL7ParseError):
    code = "missing_required_field"


class UnsupportedHL7VersionError(HL7ParseError):
    code = "unsupported_hl7_version"


class UnsupportedHL7MessageTypeError(HL7ParseError):
    code = "unsupported_message_type"


class MissingRequiredSegmentError(HL7ParseError):
    code = "missing_required_segment"


class InvalidSegmentOrderError(HL7ParseError):
    code = "invalid_segment_order"


@dataclass(frozen=True, slots=True)
class ParsedHL7Message:
    """Normalized metadata and parsed HL7 structure."""

    version: str
    message_code: str
    trigger_event: str
    message_structure: str
    control_id: str
    message_datetime: str
    sending_application: str
    sending_facility: str
    receiving_application: str
    receiving_facility: str
    segment_names: tuple[str, ...]
    parsed_message: Any = field(repr=False, compare=False)


def _normalize_message(raw_message: str) -> str:
    """Normalize line endings without changing HL7 field contents."""

    if not isinstance(raw_message, str):
        raise MalformedHL7MessageError("HL7 input must be a string.")

    if not raw_message.strip():
        raise EmptyMessageError("HL7 message cannot be empty.")

    if "\x00" in raw_message:
        raise MalformedHL7MessageError("HL7 message contains a null character.")

    normalized = raw_message.replace("\r\n", "\r").replace("\n", "\r")
    normalized = normalized.strip("\r")

    if not normalized:
        raise EmptyMessageError("HL7 message cannot be empty.")

    return normalized


def _get_field_value(message: Any, field_number: int) -> str:
    """Extract a top-level MSH field value."""

    field = getattr(message.msh, f"msh_{field_number}", None)

    if field is None:
        return ""

    value = getattr(field, "value", None)

    if value is None:
        return ""

    return str(value).strip()


def _get_component_value(
    message: Any,
    field_number: int,
    component_number: int,
) -> str:
    """Extract a component from a composite MSH field."""

    field = getattr(message.msh, f"msh_{field_number}", None)

    if field is None:
        return ""

    component = getattr(
        field,
        f"msh_{field_number}_{component_number}",
        None,
    )

    if component is None:
        return ""

    value = getattr(component, "value", None)

    if value is None:
        return ""

    return str(value).strip()


def _extract_message_type(message: Any) -> tuple[str, str, str]:
    """Extract MSH-9 message code, trigger event, and structure."""

    message_code = _get_component_value(message, 9, 1)
    trigger_event = _get_component_value(message, 9, 2)
    message_structure = _get_component_value(message, 9, 3)

    # Fallback for parser representations where composite components
    # are not populated individually.
    if not message_code:
        components = _get_field_value(message, 9).split("^")
        message_code = components[0].strip() if components else ""
        trigger_event = components[1].strip() if len(components) > 1 else ""
        message_structure = components[2].strip() if len(components) > 2 else ""

    return message_code, trigger_event, message_structure


def _extract_segment_names(normalized: str) -> tuple[str, ...]:
    """Extract and validate three-character HL7 segment identifiers."""
    segments = []

    for line in normalized.split(chr(13)):
        if not line or "|" not in line:
            raise MalformedHL7MessageError(
                "HL7 message contains an empty or structurally invalid segment."
            )

        segment_name = line.split("|", maxsplit=1)[0]

        if (
            len(segment_name) != 3
            or not segment_name.isascii()
            or not segment_name[0].isalpha()
            or not segment_name.isascii()
            or not segment_name.isalnum()
            or not segment_name.isupper()
        ):
            raise MalformedHL7MessageError("HL7 message contains an invalid segment identifier.")

        segments.append(segment_name)

    if not segments:
        raise MalformedHL7MessageError("HL7 message contains no segments.")

    return tuple(segments)


def _get_segment_field(message: Any, segment_name: str, field_number: int) -> Any:
    """Return a parsed field from a named HL7 segment."""
    segment = getattr(message, segment_name.lower(), None)

    if segment is None:
        return None

    return getattr(segment, f"{segment_name.lower()}_{field_number}", None)


def _get_component_values(field: Any) -> tuple[str, ...]:
    """Return the values of a composite field's components."""
    if field is None:
        return ()

    return tuple(str(getattr(component, "value", "") or "").strip() for component in field.children)


def _validate_adt_a01_profile(
    message: Any,
    message_code: str,
    trigger_event: str,
    message_structure: str,
    segment_names: tuple[str, ...],
) -> None:
    """Enforce the initial HL7 v2.5.1 ADT^A01 application profile."""
    if (message_code, trigger_event, message_structure) != (
        "ADT",
        "A01",
        "ADT_A01",
    ):
        raise UnsupportedHL7MessageTypeError(
            "Only ADT^A01^ADT_A01 messages are currently supported."
        )

    required = ("MSH", "EVN", "PID", "PV1")

    for segment in required:
        if segment_names.count(segment) == 0:
            raise MissingRequiredSegmentError(f"Required {segment} segment is missing.")

        if segment_names.count(segment) > 1:
            raise MalformedHL7MessageError(f"Duplicate {segment} segments are not supported.")

    if segment_names[0] != "MSH":
        raise InvalidSegmentOrderError("MSH must be the first segment.")

    positions = [segment_names.index(segment) for segment in required]

    if positions != sorted(positions):
        raise InvalidSegmentOrderError(
            "Required ADT^A01 segments must appear in MSH, EVN, PID, PV1 order."
        )

    # EVN: the event type and recorded date/time must be present.
    evn_type = _get_segment_field(message, "EVN", 1)
    evn_datetime = _get_segment_field(message, "EVN", 2)

    if not evn_type or str(evn_type.value or "").strip() != "A01":
        raise MissingRequiredFieldError("EVN-1 must contain A01.")

    if not evn_datetime or not str(evn_datetime.value or "").strip():
        raise MissingRequiredFieldError("EVN-2 (Recorded Date/Time) is required.")

    # PID: require an identifier and at least one patient-name component.
    patient_identifier = _get_component_values(_get_segment_field(message, "PID", 3))
    patient_name = _get_component_values(_get_segment_field(message, "PID", 5))

    if not patient_identifier or not patient_identifier[0]:
        raise MissingRequiredFieldError("PID-3 must contain a patient identifier.")

    if not any(patient_name[:2]):
        raise MissingRequiredFieldError("PID-5 must contain a family name or given name.")

    # PV1: patient class is required by this application profile.
    patient_class = _get_segment_field(message, "PV1", 2)

    if not patient_class or not str(patient_class.value or "").strip():
        raise MissingRequiredFieldError("PV1-2 (Patient Class) is required.")


def parse_hl7_message(
    raw_message: str,
    *,
    max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES,
) -> ParsedHL7Message:
    """Parse and strictly validate an HL7v2 message.

    Only HL7 v2.5.1 is accepted by this initial implementation.
    Message-type-specific transformation support is handled separately.

    The original message is not retained in the returned metadata.
    """

    if max_message_bytes <= 0:
        raise ValueError("max_message_bytes must be greater than zero.")

    normalized = _normalize_message(raw_message)

    message_size = len(normalized.encode("utf-8"))

    if message_size > max_message_bytes:
        raise MessageTooLargeError(f"HL7 message exceeds the {max_message_bytes}-byte limit.")

    first_segment = normalized.split("\r", maxsplit=1)[0]

    if not first_segment.startswith("MSH|"):
        raise MalformedHL7MessageError("The first HL7 segment must be an MSH segment.")

    try:
        parsed = parse_message(
            normalized,
            validation_level=VALIDATION_LEVEL.STRICT,
            find_groups=True,
            force_validation=True,
        )
    except (HL7apyException, ValueError):
        # Do not expose parser internals or message contents in API errors.
        raise MalformedHL7MessageError("HL7 message failed strict structural validation.") from None

    version = _get_field_value(parsed, 12)

    if not version:
        raise MissingRequiredFieldError("MSH-12 (Version ID) is required.")

    if version not in SUPPORTED_HL7_VERSIONS:
        raise UnsupportedHL7VersionError(f"HL7 version {version!r} is not supported.")

    control_id = _get_field_value(parsed, 10)

    if not control_id:
        raise MissingRequiredFieldError("MSH-10 (Message Control ID) is required.")

    message_code, trigger_event, message_structure = _extract_message_type(parsed)

    if not message_code or not trigger_event:
        raise MissingRequiredFieldError("MSH-9 must contain a message code and trigger event.")

    segment_names = _extract_segment_names(normalized)

    _validate_adt_a01_profile(
        parsed,
        message_code,
        trigger_event,
        message_structure,
        segment_names,
    )

    return ParsedHL7Message(
        version=version,
        message_code=message_code,
        trigger_event=trigger_event,
        message_structure=message_structure,
        control_id=control_id,
        message_datetime=_get_field_value(parsed, 7),
        sending_application=_get_field_value(parsed, 3),
        sending_facility=_get_field_value(parsed, 4),
        receiving_application=_get_field_value(parsed, 5),
        receiving_facility=_get_field_value(parsed, 6),
        segment_names=segment_names,
        parsed_message=parsed,
    )
