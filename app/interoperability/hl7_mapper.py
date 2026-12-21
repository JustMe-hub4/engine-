"""HL7 v2.5.1 ADT^A01 to FHIR R4 resource mapping."""

from __future__ import annotations

import re
from datetime import date
from typing import Any
from uuid import UUID

from app.interoperability.hl7_parser import ParsedHL7Message


class HL7MappingError(ValueError):
    """Raised when an HL7 message cannot be mapped safely to FHIR."""


GENDER_MAP = {
    "M": "male",
    "F": "female",
    "O": "other",
    "U": "unknown",
}

ENCOUNTER_CLASS_MAP = {
    "I": ("IMP", "inpatient encounter"),
    "O": ("AMB", "ambulatory"),
    "E": ("EMER", "emergency"),
    "P": ("PRENC", "pre-admission"),
}

FHIR_ACT_CODE_SYSTEM = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
FHIR_IDENTIFIER_TYPE_SYSTEM = "http://terminology.hl7.org/CodeSystem/v2-0203"


def _field(segment: Any, segment_name: str, number: int) -> Any:
    return getattr(segment, f"{segment_name.lower()}_{number}", None)


def _component_values(repetition: Any) -> dict[str, str]:
    values: dict[str, str] = {}

    for child in repetition.children:
        raw_value = child.value

        # HL7apy may wrap composite subcomponent values
        # in datatype objects such as IS.
        raw_value = getattr(raw_value, "value", raw_value)

        values[child.name] = str(raw_value or "").strip()

    return values


def _repetitions(field: Any) -> list[Any]:
    """Return every repetition exposed by an HL7apy ElementProxy."""
    if field is None:
        return []

    try:
        return list(field)
    except TypeError as exc:
        raise HL7MappingError("Unable to read an HL7 repeating field.") from exc


def _parse_hl7_date(value: str, field_name: str) -> str:
    """Convert HL7 YYYY[MM[DD]] date precision to FHIR date."""
    value = value.strip()

    if not re.fullmatch(r"\d{4}(?:\d{2}(?:\d{2})?)?", value):
        raise HL7MappingError(f"{field_name} contains an unsupported date format.")

    if value[:4] == "0000":
        raise HL7MappingError(f"{field_name} contains an invalid year.")

    if len(value) == 4:
        return value

    if len(value) == 6:
        year, month = int(value[:4]), int(value[4:6])
        if not 1 <= month <= 12:
            raise HL7MappingError(f"{field_name} contains an invalid month.")
        return f"{year:04d}-{month:02d}"

    try:
        parsed = date(
            int(value[:4]),
            int(value[4:6]),
            int(value[6:8]),
        )
    except ValueError as exc:
        raise HL7MappingError(f"{field_name} contains an invalid calendar date.") from exc

    return parsed.isoformat()


def _parse_hl7_datetime(value: str, field_name: str) -> str:
    """Convert HL7 v2 DTM precision to a valid FHIR R4 dateTime."""
    value = value.strip()

    match = re.fullmatch(
        r"(?P<date>\d{4}(?:\d{2}(?:\d{2})?)?)"
        r"(?P<time>\d{2}(?:\d{2}(?:\d{2}(?:\.\d{1,4})?)?)?)?"
        r"(?P<timezone>[+-]\d{4})?",
        value,
    )

    if not match:
        raise HL7MappingError(f"{field_name} contains an unsupported date/time format.")

    date_part = match.group("date")
    time_part = match.group("time")
    timezone_part = match.group("timezone")

    year = int(date_part[:4])

    if year == 0:
        raise HL7MappingError(f"{field_name} contains an invalid year.")

    if len(date_part) >= 6:
        month = int(date_part[4:6])
        if not 1 <= month <= 12:
            raise HL7MappingError(f"{field_name} contains an invalid month.")

    if len(date_part) == 8:
        try:
            date(year, int(date_part[4:6]), int(date_part[6:8]))
        except ValueError as exc:
            raise HL7MappingError(f"{field_name} contains an invalid calendar date.") from exc

    if not time_part:
        if timezone_part:
            raise HL7MappingError(f"{field_name} cannot contain a timezone without a time.")

        if len(date_part) == 4:
            return date_part

        if len(date_part) == 6:
            return f"{date_part[:4]}-{date_part[4:6]}"

        return f"{date_part[:4]}-{date_part[4:6]}-{date_part[6:8]}"

    if len(time_part) == 2:
        raise HL7MappingError(
            f"{field_name} has hour-only precision, which FHIR dateTime cannot represent."
        )

    if not timezone_part:
        raise HL7MappingError(
            f"{field_name} requires an explicit timezone offset for FHIR dateTime."
        )

    hour = int(time_part[:2])
    minute = int(time_part[2:4])
    second = int(time_part[4:6]) if len(time_part) >= 6 else 0

    if hour > 23 or minute > 59 or second > 60:
        raise HL7MappingError(f"{field_name} contains an invalid time.")

    fraction_match = re.search(r"\.(\d{1,4})$", time_part)
    fraction = fraction_match.group(1) if fraction_match else ""

    offset_hour = int(timezone_part[1:3])
    offset_minute = int(timezone_part[3:5])

    if offset_hour > 14 or offset_minute > 59 or (offset_hour == 14 and offset_minute != 0):
        raise HL7MappingError(f"{field_name} contains an invalid timezone offset.")

    formatted_date = f"{date_part[:4]}-{date_part[4:6]}-{date_part[6:8]}"

    formatted_time = f"{hour:02d}:{minute:02d}:{second:02d}"

    if fraction:
        formatted_time += f".{fraction}"

    formatted_timezone = f"{timezone_part[0]}{timezone_part[1:3]}:{timezone_part[3:5]}"

    return f"{formatted_date}T{formatted_time}{formatted_timezone}"


def _map_identifier(repetition: Any) -> dict[str, Any] | None:
    components = _component_values(repetition)

    value = components.get("CX_1", "")
    if not value:
        return None

    identifier: dict[str, Any] = {"value": value}

    identifier_type = components.get("CX_5")
    if identifier_type:
        identifier["type"] = {
            "coding": [
                {
                    "system": FHIR_IDENTIFIER_TYPE_SYSTEM,
                    "code": identifier_type,
                }
            ]
        }

    authority = next(
        (child for child in repetition.children if child.name == "CX_4"),
        None,
    )

    if authority is not None:
        authority_components = _component_values(authority)
        namespace = authority_components.get("HD_1", "")
        universal_id = authority_components.get("HD_2", "")
        universal_id_type = authority_components.get("HD_3", "")

        if universal_id and universal_id_type == "ISO":
            arcs = universal_id.split(".")
            valid_arcs = len(arcs) >= 2 and all(
                re.fullmatch(r"(?:0|[1-9]\d*)", arc) for arc in arcs
            )

            if valid_arcs:
                first_arc, second_arc = int(arcs[0]), int(arcs[1])
                valid_arcs = first_arc <= 2 and (first_arc == 2 or second_arc <= 39)

            if not valid_arcs:
                raise HL7MappingError(
                    "PID-3 assigning authority contains an invalid ISO object identifier."
                )

            identifier["system"] = f"urn:oid:{universal_id}"

        elif universal_id and universal_id_type == "UUID":
            try:
                parsed_uuid = UUID(universal_id)
            except ValueError:
                raise HL7MappingError(
                    "PID-3 assigning authority contains an invalid UUID."
                ) from None

            if str(parsed_uuid) != universal_id.lower():
                raise HL7MappingError("PID-3 assigning authority UUID must use canonical format.")

            identifier["system"] = f"urn:uuid:{parsed_uuid}"

        if namespace or universal_id:
            identifier["assigner"] = {"display": namespace or universal_id}

    return identifier


def _map_patient(parsed: Any) -> dict[str, Any]:
    pid = parsed.pid

    identifiers = [
        mapped
        for repetition in _repetitions(_field(pid, "PID", 3))
        if (mapped := _map_identifier(repetition)) is not None
    ]

    if not identifiers:
        raise HL7MappingError("PID-3 contains no usable patient identifier.")

    names = []

    for repetition in _repetitions(_field(pid, "PID", 5)):
        components = _component_values(repetition)

        name: dict[str, Any] = {}

        family = components.get("XPN_1")
        given = [value for value in (components.get("XPN_2"), components.get("XPN_3")) if value]
        suffix = components.get("XPN_4")
        prefix = components.get("XPN_5")

        if family:
            name["family"] = family
        if given:
            name["given"] = given
        if prefix:
            name["prefix"] = [prefix]
        if suffix:
            name["suffix"] = [suffix]

        if name:
            names.append(name)

    if not names:
        raise HL7MappingError("PID-5 contains no usable patient name.")

    patient: dict[str, Any] = {
        "resourceType": "Patient",
        "identifier": identifiers,
        "name": names,
    }

    birth_date_field = _field(pid, "PID", 7)
    birth_date = str(getattr(birth_date_field, "value", "") or "").strip()

    if birth_date:
        patient["birthDate"] = _parse_hl7_date(
            birth_date,
            "PID-7",
        )

    gender_field = _field(pid, "PID", 8)
    gender_code = str(getattr(gender_field, "value", "") or "").strip().upper()

    if gender_code:
        if gender_code not in GENDER_MAP:
            raise HL7MappingError(
                f"PID-8 administrative sex code {gender_code!r} has no configured FHIR mapping."
            )
        patient["gender"] = GENDER_MAP[gender_code]

    return patient


def _map_encounter(parsed: Any, patient: dict[str, Any]) -> dict[str, Any]:
    pv1 = parsed.pv1

    patient_class_field = _field(pv1, "PV1", 2)
    patient_class = str(getattr(patient_class_field, "value", "") or "").strip().upper()

    if patient_class not in ENCOUNTER_CLASS_MAP:
        raise HL7MappingError(
            f"PV1-2 patient class {patient_class!r} has no configured FHIR mapping."
        )

    class_code, class_display = ENCOUNTER_CLASS_MAP[patient_class]

    encounter: dict[str, Any] = {
        "resourceType": "Encounter",
        "status": "in-progress",
        "class": {
            "system": FHIR_ACT_CODE_SYSTEM,
            "code": class_code,
            "display": class_display,
        },
        "subject": {
            "identifier": patient["identifier"][0],
        },
    }

    location_field = _field(pv1, "PV1", 3)
    location_repetitions = _repetitions(location_field)

    if location_repetitions:
        components = _component_values(location_repetitions[0])
        location_parts = [components.get(f"PL_{number}", "") for number in (1, 2, 3, 4)]
        location_display = ", ".join(part for part in location_parts if part)

        if location_display:
            encounter["location"] = [
                {
                    "location": {
                        "display": location_display,
                    }
                }
            ]

    admission_field = _field(pv1, "PV1", 44)
    admission_datetime = str(getattr(admission_field, "value", "") or "").strip()

    if admission_datetime:
        encounter["period"] = {
            "start": _parse_hl7_datetime(
                admission_datetime,
                "PV1-44",
            )
        }

    return encounter


def map_adt_a01_to_fhir(
    message: ParsedHL7Message,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Map a validated ADT^A01 message to FHIR R4 Patient and Encounter."""
    if (
        message.version != "2.5.1"
        or message.message_code != "ADT"
        or message.trigger_event != "A01"
        or message.message_structure != "ADT_A01"
    ):
        raise HL7MappingError("Only validated HL7 v2.5.1 ADT^A01 messages can be mapped.")

    patient = _map_patient(message.parsed_message)
    encounter = _map_encounter(message.parsed_message, patient)

    return patient, encounter
