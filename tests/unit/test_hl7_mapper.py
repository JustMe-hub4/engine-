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
    "EVN|A01|20261220\r"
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
    assert encounter["period"]["start"] == "2026-12-20"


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


def test_maps_evn_2_as_fallback_when_pv1_44_is_absent():
    message = VALID_ADT_A01.replace(
        "EVN|A01|20261220",
        "EVN|A01|20261220101500+0300",
    )

    _, encounter = _map(message)

    assert encounter["period"]["start"] == "2026-12-20T10:15:00+03:00"


def test_pv1_44_takes_precedence_over_evn_2():
    message = VALID_ADT_A01.replace(
        "EVN|A01|202612200955",
        "EVN|A01|20261219",
    )
    message = _set_pv1_field(message, 44, "20261220101500+0300")

    _, encounter = _map(message)

    assert encounter["period"]["start"] == "2026-12-20T10:15:00+03:00"


def test_rejects_unzoned_evn_2_timestamp_as_fallback():
    message = VALID_ADT_A01.replace(
        "EVN|A01|20261220",
        "EVN|A01|202612200955",
    )

    with pytest.raises(HL7MappingError, match="EVN-2.*timezone"):
        _map(message)


def test_maps_patient_address_with_nested_street_components():
    message = VALID_ADT_A01.replace(
        "|F\r",
        "|F|||123 MAIN ST&Main Street&123^APT 4^NAIROBI^NAIROBI^00100^KEN^H\r",
    )

    patient, _ = _map(message)

    assert patient["address"] == [
        {
            "use": "home",
            "line": ["123 MAIN ST", "Main Street", "123", "APT 4"],
            "city": "NAIROBI",
            "state": "NAIROBI",
            "postalCode": "00100",
            "country": "KEN",
        }
    ]


def test_preserves_repeating_patient_addresses():
    message = VALID_ADT_A01.replace(
        "|F\r",
        "|F|||123 MAIN ST^^NAIROBI^^00100^KEN^H~456 OAK ST^^MOMBASA^^80100^KEN^O\r",
    )

    patient, _ = _map(message)

    assert patient["address"] == [
        {
            "use": "home",
            "line": ["123 MAIN ST"],
            "city": "NAIROBI",
            "postalCode": "00100",
            "country": "KEN",
        },
        {
            "use": "work",
            "line": ["456 OAK ST"],
            "city": "MOMBASA",
            "postalCode": "80100",
            "country": "KEN",
        },
    ]


@pytest.mark.parametrize(
    ("hl7_use", "expected_use"),
    [
        ("H", "home"),
        ("O", "work"),
        ("C", "temp"),
    ],
)
def test_maps_supported_patient_address_use(hl7_use, expected_use):
    message = VALID_ADT_A01.replace(
        "|F\r",
        f"|F|||123 MAIN ST^^^^^KEN^{hl7_use}\r",
    )

    patient, _ = _map(message)

    assert patient["address"][0]["use"] == expected_use


@pytest.mark.parametrize("hl7_use", ["P", "BA"])
def test_omits_empty_patient_address_components_and_unknown_use(hl7_use):
    message = VALID_ADT_A01.replace(
        "|F\r",
        f"|F|||123 MAIN ST^^^^^KEN^{hl7_use}\r",
    )

    patient, _ = _map(message)

    assert patient["address"] == [
        {
            "line": ["123 MAIN ST"],
            "country": "KEN",
        }
    ]


def test_maps_pv1_19_visit_identifier():
    message = _set_pv1_field(
        VALID_ADT_A01,
        19,
        "VISIT-001^^^HOSP^VN",
    )

    _, encounter = _map(message)

    assert encounter["identifier"] == [
        {
            "value": "VISIT-001",
            "type": {
                "coding": [
                    {
                        "system": "http://terminology.hl7.org/CodeSystem/v2-0203",
                        "code": "VN",
                    }
                ]
            },
            "assigner": {"display": "HOSP"},
        }
    ]


def test_omits_encounter_identifier_when_pv1_19_is_empty():
    _, encounter = _map(VALID_ADT_A01)

    assert "identifier" not in encounter


def test_reports_pv1_19_invalid_assigning_authority():
    message = _set_pv1_field(
        VALID_ADT_A01,
        19,
        "VISIT-001^^^HOSP&3.2&ISO^VN",
    )

    with pytest.raises(HL7MappingError, match="PV1-19"):
        _map(message)


def test_maps_pv1_7_attending_doctor():
    message = _set_pv1_field(
        VALID_ADT_A01,
        7,
        "12345^DOE^JANE^^^^^^HOSP^^^^DN",
    )

    _, encounter = _map(message)

    participant = encounter["participant"][0]
    assert participant["type"][0]["coding"][0]["code"] == "ATND"
    assert participant["individual"] == {
        "identifier": {
            "value": "12345",
            "type": {
                "coding": [
                    {
                        "system": "http://terminology.hl7.org/CodeSystem/v2-0203",
                        "code": "DN",
                    }
                ]
            },
            "assigner": {"display": "HOSP"},
        },
        "display": "JANE DOE",
    }


def test_preserves_repeating_pv1_7_attending_doctors():
    message = _set_pv1_field(
        VALID_ADT_A01,
        7,
        "12345^DOE^JANE^^^^^^HOSP^^^^DN~67890^SMITH^JOHN^^^^^^CLINIC^^^^NPI",
    )

    _, encounter = _map(message)

    participants = encounter["participant"]
    assert len(participants) == 2
    assert participants[0]["individual"]["display"] == "JANE DOE"
    assert participants[1]["individual"]["display"] == "JOHN SMITH"
    assert participants[1]["individual"]["identifier"]["value"] == "67890"
    assert participants[1]["individual"]["identifier"]["type"]["coding"][0]["code"] == "NPI"


def test_omits_encounter_participant_when_pv1_7_is_empty():
    _, encounter = _map(VALID_ADT_A01)

    assert "participant" not in encounter


def test_maps_all_pv1_7_attending_doctor_name_components_and_oid():
    message = _set_pv1_field(
        VALID_ADT_A01,
        7,
        "12345^DOE&SMITH^JANE^ANN^JR^DR^^^HOSP&1.2.3&ISO^^^^NPI",
    )
    _, encounter = _map(message)
    identifier = encounter["participant"][0]["individual"]["identifier"]

    assert encounter["participant"][0]["individual"]["display"] == ("DR JANE ANN DOE SMITH JR")
    assert identifier["value"] == "12345"
    assert identifier["system"] == "urn:oid:1.2.3"
    assert identifier["assigner"] == {"display": "HOSP"}
    assert identifier["type"]["coding"][0]["code"] == "NPI"


def test_rejects_invalid_pv1_7_iso_assigning_authority_oid():
    message = _set_pv1_field(
        VALID_ADT_A01,
        7,
        "12345^DOE&SMITH^JANE^ANN^JR^DR^^^HOSP&1.2..3&ISO^^^^NPI",
    )

    with pytest.raises(HL7MappingError, match="PV1-7"):
        _map(message)
