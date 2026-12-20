"""Tests for strict HL7v2 parsing."""

import pytest

from app.interoperability.hl7_parser import (
    EmptyMessageError,
    MalformedHL7MessageError,
    MessageTooLargeError,
    MissingRequiredFieldError,
    ParsedHL7Message,
    UnsupportedHL7VersionError,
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


def test_parses_valid_adt_a01_message():
    result = parse_hl7_message(VALID_ADT_A01)

    assert isinstance(result, ParsedHL7Message)
    assert result.version == "2.5.1"
    assert result.message_code == "ADT"
    assert result.trigger_event == "A01"
    assert result.message_structure == "ADT_A01"
    assert result.control_id == "MSG00001"
    assert result.sending_application == "SENDING_APP"
    assert result.receiving_application == "RECEIVING_APP"
    assert result.segment_names == ("MSH", "EVN", "PID", "PV1")
    assert result.parsed_message is not None


def test_normalizes_line_feed_separators():
    message = VALID_ADT_A01.replace("\r", "\n")

    result = parse_hl7_message(message)

    assert result.message_code == "ADT"
    assert result.trigger_event == "A01"


def test_normalizes_windows_line_endings():
    message = VALID_ADT_A01.replace("\r", "\r\n")

    result = parse_hl7_message(message)

    assert result.version == "2.5.1"


def test_rejects_empty_message():
    with pytest.raises(EmptyMessageError):
        parse_hl7_message("")


def test_rejects_whitespace_only_message():
    with pytest.raises(EmptyMessageError):
        parse_hl7_message("   \r\n  ")


def test_rejects_non_string_input():
    with pytest.raises(MalformedHL7MessageError):
        parse_hl7_message(None)


def test_rejects_null_character():
    with pytest.raises(MalformedHL7MessageError):
        parse_hl7_message(VALID_ADT_A01 + "\x00")


def test_rejects_message_without_msh():
    with pytest.raises(MalformedHL7MessageError):
        parse_hl7_message("PID|1||12345\r")


def test_rejects_oversized_message():
    with pytest.raises(MessageTooLargeError):
        parse_hl7_message(
            VALID_ADT_A01,
            max_message_bytes=10,
        )


def test_rejects_missing_control_id():
    message = VALID_ADT_A01.replace(
        "MSG00001",
        "",
    )

    with pytest.raises((MissingRequiredFieldError, MalformedHL7MessageError)):
        parse_hl7_message(message)


def test_rejects_unsupported_hl7_version():
    message = VALID_ADT_A01.replace(
        "|2.5.1\r",
        "|2.4\r",
    )

    with pytest.raises(
        (
            UnsupportedHL7VersionError,
            MalformedHL7MessageError,
        )
    ):
        parse_hl7_message(message)


def test_rejects_invalid_maximum_size():
    with pytest.raises(ValueError):
        parse_hl7_message(
            VALID_ADT_A01,
            max_message_bytes=0,
        )


def test_does_not_retain_raw_message_as_metadata():
    result = parse_hl7_message(VALID_ADT_A01)

    assert not hasattr(result, "raw_message")
    assert result.control_id == "MSG00001"


def test_parsed_message_is_excluded_from_repr():
    result = parse_hl7_message(VALID_ADT_A01)

    representation = repr(result)

    assert "parsed_message" not in representation
    assert "DOE" not in representation
    assert "12345" not in representation


def test_parsed_message_is_still_available_for_internal_mapping():
    result = parse_hl7_message(VALID_ADT_A01)

    assert result.parsed_message is not None
    assert result.parsed_message.msh is not None


def test_parse_errors_do_not_expose_original_exception():
    invalid_message = "MSH|^~\\&|INVALID"

    with pytest.raises(MalformedHL7MessageError) as error:
        parse_hl7_message(invalid_message)

    assert error.value.__cause__ is None
    assert error.value.__suppress_context__ is True


def test_rejects_unsupported_message_type():
    from app.interoperability.hl7_parser import (
        UnsupportedHL7MessageTypeError,
    )

    message = VALID_ADT_A01.replace(
        "ADT^A01^ADT_A01",
        "ADT^A08^ADT_A01",
    )

    with pytest.raises(UnsupportedHL7MessageTypeError):
        parse_hl7_message(message)


def test_rejects_incorrect_required_segment_order():
    from app.interoperability.hl7_parser import InvalidSegmentOrderError

    message = VALID_ADT_A01.replace(
        "EVN|A01|202612200955\r",
        "",
    ).replace(
        "PID|1||12345^^^HOSP^MR||DOE^JANE||19900101|F\r",
        "PID|1||12345^^^HOSP^MR||DOE^JANE||19900101|F\rEVN|A01|202612200955\r",
    )

    with pytest.raises(InvalidSegmentOrderError):
        parse_hl7_message(message)


def test_rejects_invalid_segment_identifier():
    message = VALID_ADT_A01.replace(
        "EVN|A01|202612200955",
        "INVALID|A01|202612200955",
    )

    with pytest.raises(MalformedHL7MessageError):
        parse_hl7_message(message)


def test_rejects_duplicate_required_segment():
    message = VALID_ADT_A01.replace(
        "PV1|1|I|WARD^101^1\r",
        "PV1|1|I|WARD^101^1\rPV1|2|I|WARD^102^1\r",
    )

    with pytest.raises(MalformedHL7MessageError):
        parse_hl7_message(message)


def test_rejects_wrong_evn_event_type():
    from app.interoperability.hl7_parser import MissingRequiredFieldError

    message = VALID_ADT_A01.replace("EVN|A01|", "EVN|A08|")

    with pytest.raises(MissingRequiredFieldError):
        parse_hl7_message(message)


def test_rejects_missing_evn_datetime():
    from app.interoperability.hl7_parser import MissingRequiredFieldError

    message = VALID_ADT_A01.replace("EVN|A01|202612200955", "EVN|A01|")

    with pytest.raises((MissingRequiredFieldError, MalformedHL7MessageError)):
        parse_hl7_message(message)


def test_rejects_missing_patient_identifier():
    from app.interoperability.hl7_parser import MissingRequiredFieldError

    message = VALID_ADT_A01.replace(
        "12345^^^HOSP^MR",
        "^^^^",
    )

    with pytest.raises(MissingRequiredFieldError):
        parse_hl7_message(message)


def test_rejects_missing_patient_name():
    from app.interoperability.hl7_parser import MissingRequiredFieldError

    message = VALID_ADT_A01.replace("DOE^JANE", "^")

    with pytest.raises(MissingRequiredFieldError):
        parse_hl7_message(message)


def test_rejects_missing_patient_class():
    from app.interoperability.hl7_parser import MissingRequiredFieldError

    message = VALID_ADT_A01.replace("PV1|1|I|", "PV1|1||")

    with pytest.raises((MissingRequiredFieldError, MalformedHL7MessageError)):
        parse_hl7_message(message)


def test_rejects_non_ascii_segment_identifier():
    message = VALID_ADT_A01.replace("EVN|", "ÉVN|")

    with pytest.raises(MalformedHL7MessageError):
        parse_hl7_message(message)


def test_rejects_segment_without_field_separator():
    message = VALID_ADT_A01.replace(
        "EVN|A01|202612200955",
        "EVN",
    )

    with pytest.raises(MalformedHL7MessageError):
        parse_hl7_message(message)


def test_rejects_segment_identifier_starting_with_digit():
    message = VALID_ADT_A01.replace("EVN|", "1VN|")

    with pytest.raises(MalformedHL7MessageError):
        parse_hl7_message(message)


def test_rejects_empty_segment_inside_message():
    message = VALID_ADT_A01.replace(
        "EVN|A01|202612200955\r",
        "EVN|A01|202612200955\r\r",
    )

    with pytest.raises(MalformedHL7MessageError):
        parse_hl7_message(message)
