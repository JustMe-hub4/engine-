"""Tests for HL7 v2.5.1 ADT^A01 to FHIR R4 mapping."""

import pytest

from app.interoperability.hl7_mapper import (
    HL7MappingError,
    map_adt_a01_to_fhir,
)
from app.interoperability.hl7_parser import (
    MalformedHL7MessageError,
    parse_hl7_message,
)

VALID_ADT_A01 = (
    "MSH|^~\\&|SENDING_APP|SENDING_FAC|"
    "RECEIVING_APP|RECEIVING_FAC|202612200955||"
    "ADT^A01^ADT_A01|MSG00001|P|2.5.1\r"
    "EVN|A01|202612200955\r"
    "PID|1||12345^^^HOSP^MR||DOE^JANE||19900101|F\r"
    "PV1|1|I|WARD^101^1\r"
)


def _map(message: str):
    parsed = parse_hl7_message(message)
    return map_adt_a01_to_fhir(parsed)


def _set_pv1_field(message: str, field_number: int, value: str) -> str:
    lines = message.split("\r")
    pv1_index = next(index for index, line in enumerate(lines) if line.startswith("PV1|"))

    fields = lines[pv1_index].split("|")
    fields.extend([""] * max(0, field_number + 1 - len(fields)))
    fields[field_number] = value
    lines[pv1_index] = "|".join(fields)

    return "\r".join(lines)


def test_maps_valid_adt_a01_to_patient_and_encounter():
    patient, encounter = _map(VALID_ADT_A01)

    assert patient == {
        "resourceType": "Patient",
        "identifier": [
            {
                "value": "12345",
                "type": {
                    "coding": [
                        {
                            "system": "http://terminology.hl7.org/CodeSystem/v2-0203",
                            "code": "MR",
                        }
                    ]
                },
                "assigner": {"display": "HOSP"},
            }
        ],
        "name": [
            {
                "family": "DOE",
                "given": ["JANE"],
            }
        ],
        "birthDate": "1990-01-01",
        "gender": "female",
    }

    assert encounter["resourceType"] == "Encounter"
    assert encounter["status"] == "in-progress"
    assert encounter["class"]["code"] == "IMP"
    assert encounter["subject"]["identifier"]["value"] == "12345"
    assert encounter["location"][0]["location"]["display"] == "WARD, 101, 1"
    assert "period" not in encounter


@pytest.mark.parametrize(
    "oid",
    ["1.2.840.10045", "2.16.840.1", "0.9.2342"],
)
def test_maps_valid_iso_assigning_authority_oid(oid):
    message = VALID_ADT_A01.replace(
        "12345^^^HOSP^MR",
        f"12345^^^HOSP&{oid}&ISO^MR",
    )

    patient, _ = _map(message)

    assert patient["identifier"][0]["system"] == f"urn:oid:{oid}"


@pytest.mark.parametrize(
    "oid",
    ["3.1.2", "1.40.1", "1.2..3", "1.02.3"],
)
def test_rejects_invalid_iso_assigning_authority_oid(oid):
    message = VALID_ADT_A01.replace(
        "12345^^^HOSP^MR",
        f"12345^^^HOSP&{oid}&ISO^MR",
    )

    with pytest.raises(HL7MappingError, match="object identifier"):
        _map(message)


@pytest.mark.parametrize(
    "uuid_value",
    [
        "550e8400-e29b-41d4-a716-446655440000",
        "00000000-0000-0000-0000-000000000001",
    ],
)
def test_maps_valid_uuid_assigning_authority(uuid_value):
    message = VALID_ADT_A01.replace(
        "12345^^^HOSP^MR",
        f"12345^^^HOSP&{uuid_value}&UUID^MR",
    )

    patient, _ = _map(message)

    assert patient["identifier"][0]["system"] == f"urn:uuid:{uuid_value}"


@pytest.mark.parametrize(
    "uuid_value",
    [
        "not-a-uuid",
        "550e8400e29b41d4a716446655440000",
        "550e8400-e29b-41d4-a716-44665544000Z",
    ],
)
def test_rejects_invalid_uuid_assigning_authority(uuid_value):
    message = VALID_ADT_A01.replace(
        "12345^^^HOSP^MR",
        f"12345^^^HOSP&{uuid_value}&UUID^MR",
    )

    with pytest.raises(HL7MappingError, match="UUID"):
        _map(message)


@pytest.mark.parametrize("birth_date", ["0000", "000001", "00000101"])
def test_rejects_year_zero_in_patient_birth_date(birth_date):
    from app.interoperability.hl7_mapper import _parse_hl7_date

    with pytest.raises(HL7MappingError, match="year"):
        _parse_hl7_date(birth_date, "PID-7")


def test_preserves_repeating_patient_identifiers():
    message = VALID_ADT_A01.replace(
        "12345^^^HOSP^MR",
        "12345^^^HOSP^MR~67890^^^CLINIC^PI",
    )

    patient, _ = _map(message)

    assert [item["value"] for item in patient["identifier"]] == [
        "12345",
        "67890",
    ]

    assert patient["identifier"][1]["assigner"]["display"] == "CLINIC"
    assert patient["identifier"][1]["type"]["coding"][0]["code"] == "PI"


def test_preserves_repeating_patient_names():
    message = VALID_ADT_A01.replace(
        "DOE^JANE",
        "DOE^JANE~SMITH^JANET",
    )

    patient, _ = _map(message)

    assert patient["name"] == [
        {"family": "DOE", "given": ["JANE"]},
        {"family": "SMITH", "given": ["JANET"]},
    ]


def test_maps_all_patient_name_components():
    message = VALID_ADT_A01.replace(
        "DOE^JANE",
        "DOE^JANE^MARIE^JR^DR",
    )

    patient, _ = _map(message)

    assert patient["name"] == [
        {
            "family": "DOE",
            "given": ["JANE", "MARIE"],
            "suffix": ["JR"],
            "prefix": ["DR"],
        }
    ]


def test_maps_administrative_sex_codes():
    cases = {
        "M": "male",
        "F": "female",
        "O": "other",
        "U": "unknown",
    }

    for hl7_code, fhir_gender in cases.items():
        message = VALID_ADT_A01.replace("|F\r", f"|{hl7_code}\r")
        patient, _ = _map(message)
        assert patient["gender"] == fhir_gender


def test_rejects_unmapped_administrative_sex():
    message = VALID_ADT_A01.replace("|F\r", "|A\r")

    with pytest.raises(HL7MappingError, match="PID-8"):
        _map(message)


def test_maps_supported_patient_classes():
    cases = {
        "I": "IMP",
        "O": "AMB",
        "E": "EMER",
        "P": "PRENC",
    }

    for hl7_code, fhir_code in cases.items():
        message = VALID_ADT_A01.replace(
            "PV1|1|I|",
            f"PV1|1|{hl7_code}|",
        )
        _, encounter = _map(message)
        assert encounter["class"]["code"] == fhir_code


def test_rejects_unmapped_patient_class():
    message = VALID_ADT_A01.replace("PV1|1|I|", "PV1|1|R|")

    with pytest.raises(HL7MappingError, match="PV1-2"):
        _map(message)


@pytest.mark.parametrize(
    ("hl7_value", "expected"),
    [
        ("2026", "2026"),
        ("202612", "2026-12"),
        ("20261220", "2026-12-20"),
    ],
)
def test_preserves_partial_admission_date_precision(hl7_value, expected):
    message = _set_pv1_field(VALID_ADT_A01, 44, hl7_value)

    _, encounter = _map(message)

    assert encounter["period"]["start"] == expected


def test_maps_admission_datetime_with_timezone():
    message = _set_pv1_field(
        VALID_ADT_A01,
        44,
        "20261220101500+0300",
    )

    _, encounter = _map(message)

    assert encounter["period"]["start"] == "2026-12-20T10:15:00+03:00"


def test_maps_minute_precision_with_timezone():
    message = _set_pv1_field(
        VALID_ADT_A01,
        44,
        "202612201015-0500",
    )

    _, encounter = _map(message)

    assert encounter["period"]["start"] == "2026-12-20T10:15:00-05:00"


def test_preserves_fractional_seconds():
    message = _set_pv1_field(
        VALID_ADT_A01,
        44,
        "20261220101530.1250+0300",
    )

    _, encounter = _map(message)

    assert encounter["period"]["start"] == "2026-12-20T10:15:30.1250+03:00"


def test_rejects_hour_only_admission_precision():
    message = _set_pv1_field(VALID_ADT_A01, 44, "2026122010")

    with pytest.raises(HL7MappingError, match="precision"):
        _map(message)


@pytest.mark.parametrize(
    "hl7_value",
    [
        "202612201015",
        "20261220101530",
    ],
)
def test_rejects_timed_admission_without_timezone(hl7_value):
    message = _set_pv1_field(VALID_ADT_A01, 44, hl7_value)

    with pytest.raises(HL7MappingError, match="timezone"):
        _map(message)


@pytest.mark.parametrize(
    "hl7_value",
    [
        "20261320",
        "20260230",
        "202612201015+1500",
        "202612201015+0360",
    ],
)
def test_rejects_invalid_hl7_admission_datetime(hl7_value):
    message = _set_pv1_field(VALID_ADT_A01, 44, hl7_value)

    with pytest.raises(MalformedHL7MessageError):
        _map(message)


def test_rejects_timezone_offset_beyond_fourteen_hours():
    message = _set_pv1_field(VALID_ADT_A01, 44, "202612201015+1401")

    with pytest.raises(HL7MappingError):
        _map(message)


def test_does_not_invent_admission_datetime():
    _, encounter = _map(VALID_ADT_A01)

    assert "period" not in encounter
