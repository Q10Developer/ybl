import os
import socketserver
import threading
import traceback
import hashlib
import time
from datetime import datetime

import requests
from dotenv import load_dotenv

try:
    import frappe
except ImportError:
    frappe = None


load_dotenv()


# ==========================================================
# CONFIGURATION
# ==========================================================

QBS_URL = os.getenv("QBS_URL", "").rstrip("/")
QBS_API_KEY = os.getenv("QBS_API_KEY", "")
QBS_API_SECRET = os.getenv("QBS_API_SECRET", "")

ASTM_LISTENER_HOST = os.getenv(
    "ASTM_LISTENER_HOST",
    "0.0.0.0"
)

ASTM_LISTENER_PORTS = [
    int(port.strip())
    for port in os.getenv(
        "ASTM_LISTENER_PORTS",
        "4001,4002,4003,4004"
    ).split(",")
    if port.strip()
]

# Result-level duplicate protection.
# 24 hours by default.
ASTM_RESULT_DEDUP_TTL_SECONDS = int(
    os.getenv(
        "ASTM_RESULT_DEDUP_TTL_SECONDS",
        "86400"
    )
)

HEADERS = {
    "Authorization":
        f"token {QBS_API_KEY}:{QBS_API_SECRET}",
    "Content-Type": "application/json"
}


# ==========================================================
# ANALYZER MAPPING
# ==========================================================

INSTRUMENT_BY_PORT = {
    4001: {
        "instrument_name": "Roche c311 #1",
        "instrument_code": "C311-01"
    },
    4002: {
        "instrument_name": "Roche c311 #2",
        "instrument_code": "C311-02"
    },
    4003: {
        "instrument_name": "Roche e411 #1",
        "instrument_code": "E411-01"
    },
    4004: {
        "instrument_name": "Roche e411 #2",
        "instrument_code": "E411-02"
    }
}


# ==========================================================
# ASTM CONTROL CHARACTERS
# ==========================================================

NULL = b"\x00"
SOH = b"\x01"
STX = b"\x02"
ETX = b"\x03"
EOT = b"\x04"
ENQ = b"\x05"
ACK = b"\x06"
LF = b"\x0a"
CR = b"\x0d"
NAK = b"\x15"
ETB = b"\x17"


# ==========================================================
# RESULT-LEVEL DUPLICATE CACHE
# ==========================================================

astm_result_cache = {}
astm_result_cache_lock = threading.Lock()


def normalize_identity_value(value):

    if value is None:
        return ""

    if isinstance(value, datetime):
        return value.strftime(
            "%Y-%m-%d %H:%M:%S"
        )

    return str(value).strip()


def get_astm_result_fingerprint(
    parsed,
    result
):
    """
    Fingerprint ONE logical laboratory result.

    Deliberately excluded:
      - client IP
      - TCP source port
      - TCP connection
      - network path

    Therefore the same result arriving through another
    TCP/network path gets the same fingerprint.
    """

    identity_parts = [
        normalize_identity_value(
            parsed.get("instrument_code")
        ),
        normalize_identity_value(
            result.get("sample_id")
            or parsed.get("sample_id")
        ),
        normalize_identity_value(
            result.get("test_code")
        ),
        normalize_identity_value(
            result.get("result_datetime")
        ),
        normalize_identity_value(
            result.get("result_value")
        ),
        normalize_identity_value(
            result.get("result_status")
        ),
    ]

    identity = "|".join(identity_parts)

    return hashlib.sha256(
        identity.encode(
            "utf-8",
            errors="replace"
        )
    ).hexdigest()


def cleanup_astm_result_cache(now):

    expired_keys = [
        key
        for key, entry
        in astm_result_cache.items()
        if (
            now - entry["time"]
        ) > ASTM_RESULT_DEDUP_TTL_SECONDS
    ]

    for key in expired_keys:
        astm_result_cache.pop(
            key,
            None
        )


def claim_astm_result(
    parsed,
    result
):

    fingerprint = (
        get_astm_result_fingerprint(
            parsed,
            result
        )
    )

    now = time.monotonic()

    client_ip = (
        parsed.get("client_ip")
        or ""
    )

    listener_port = (
        parsed.get("listener_port")
    )

    with astm_result_cache_lock:

        cleanup_astm_result_cache(
            now
        )

        existing = (
            astm_result_cache.get(
                fingerprint
            )
        )

        if existing:

            age = (
                now
                - existing["time"]
            )

            print(
                f"[PORT {listener_port}] "
                "DUPLICATE ASTM RESULT SUPPRESSED "
                f"(fingerprint={fingerprint[:16]}, "
                f"age={age:.3f}s, "
                f"first_client_ip="
                f"{existing.get('client_ip')}, "
                f"duplicate_client_ip={client_ip})"
            )

            return (
                False,
                fingerprint,
                age
            )

        # Claim BEFORE QBS POST so two simultaneous
        # TCP handlers cannot both insert the result.
        astm_result_cache[
            fingerprint
        ] = {
            "time": now,
            "client_ip": client_ip,
            "listener_port": listener_port,
            "status": "claimed"
        }

    return (
        True,
        fingerprint,
        None
    )


def mark_astm_result_saved(
    fingerprint
):

    with astm_result_cache_lock:

        entry = (
            astm_result_cache.get(
                fingerprint
            )
        )

        if entry:
            entry["status"] = "saved"


def release_astm_result_claim(
    fingerprint
):
    """
    If QBS save fails, allow the same result arriving
    through the alternate path/retransmission to retry.
    """

    with astm_result_cache_lock:

        astm_result_cache.pop(
            fingerprint,
            None
        )


# ==========================================================
# GENERAL HELPERS
# ==========================================================

def log_error(
    title,
    error_text
):

    print(f"\n{title}")
    print(error_text)

    if frappe:
        try:
            frappe.log_error(
                message=error_text,
                title=title
            )
        except Exception:
            pass


def get_field(
    fields,
    index,
    default=""
):

    try:
        return fields[index]

    except (
        IndexError,
        TypeError
    ):
        return default


def split_component(
    value,
    index=0
):

    if not value:
        return ""

    parts = str(value).split("^")

    if len(parts) > index:
        return parts[index].strip()

    return ""

def extract_astm_sample_id(fields, listener_port=None):
    """
    Extract Sample ID from Roche ASTM Order (O) record.

    Confirmed analyzer formats:

    Ports 4001/4002 - Roche c311 / H7600
        O-2 example:
            4136^AM2^1^^002

        Components:
            0 = 4136   -> serial/specimen sequence
            1 = AM2    -> SAMPLE ID
            2 = 1
            3 = blank
            4 = 002

        Therefore:
            Sample ID = O-2 component index 1

    Ports 4003/4004 - Roche e411
        O-2 example:
            26C82695

        Therefore:
            Sample ID = complete O-2 / component index 0
    """

    specimen_field = (
        get_field(fields, 2, "")
        .strip()
    )

    if not specimen_field:
        return ""

    components = [
        component.strip()
        for component
        in specimen_field.split("^")
    ]

    # --------------------------------------------------
    # Roche c311 / H7600
    # Ports 4001 and 4002
    # O-2 = serial^sample_id^...
    # --------------------------------------------------

    if listener_port in (4001, 4002):

        if (
            len(components) > 1
            and components[1]
        ):
            return components[1]

        # Defensive fallback only
        if components:
            return components[0]

        return ""

    # --------------------------------------------------
    # Roche e411
    # Ports 4003 and 4004
    # O-2 = sample_id
    # --------------------------------------------------

    if listener_port in (4003, 4004):

        if components:
            return components[0]

        return ""

    # --------------------------------------------------
    # Unknown port - conservative fallback
    # --------------------------------------------------

    if components:
        return components[0]

    return ""

def now_string():

    return datetime.now().strftime(
        "%Y-%m-%d %H:%M:%S"
    )


def parse_astm_datetime(
    value
):

    if not value:
        return None

    value = str(value).strip()

    formats = [
        ("%Y%m%d%H%M%S", 14),
        ("%Y%m%d%H%M", 12),
        ("%Y%m%d", 8)
    ]

    for date_format, length in formats:

        try:

            if len(value) >= length:

                parsed = datetime.strptime(
                    value[:length],
                    date_format
                )

                return parsed.strftime(
                    "%Y-%m-%d %H:%M:%S"
                )

        except ValueError:
            continue

    return None


# ==========================================================
# ASTM FRAME / CHECKSUM
# ==========================================================

def calculate_astm_checksum(
    frame_content
):

    if isinstance(
        frame_content,
        str
    ):
        frame_content = (
            frame_content.encode(
                "ascii",
                errors="ignore"
            )
        )

    checksum = (
        sum(frame_content)
        % 256
    )

    return f"{checksum:02X}"


# def validate_astm_frame(
#     frame
# ):

#     result = {
#         "valid": False,
#         "frame_number": "",
#         "payload": "",
#         "is_intermediate": False,
#         "received_checksum": "",
#         "calculated_checksum": ""
#     }

#     if not frame.startswith(STX):
#         return result

#     etx_position = frame.find(ETX)
#     etb_position = frame.find(ETB)

#     terminator_position = -1
#     terminator = None

#     if etx_position >= 0:
#         terminator_position = etx_position
#         terminator = ETX

#     if (
#         etb_position >= 0
#         and (
#             terminator_position == -1
#             or etb_position
#             < terminator_position
#         )
#     ):
#         terminator_position = etb_position
#         terminator = ETB

#     if terminator_position < 0:
#         return result

#     checksum_content = frame[
#         1:
#         terminator_position + 1
#     ]

#     checksum_start = (
#         terminator_position + 1
#     )

#     checksum_end = (
#         checksum_start + 2
#     )

#     if len(frame) < checksum_end:
#         return result

#     received_checksum = (
#         frame[
#             checksum_start:
#             checksum_end
#         ]
#         .decode(
#             "ascii",
#             errors="ignore"
#         )
#         .upper()
#     )

#     calculated_checksum = (
#         calculate_astm_checksum(
#             checksum_content
#         )
#     )

#     frame_text = frame[
#         1:
#         terminator_position
#     ].decode(
#         "utf-8",
#         errors="ignore"
#     )

#     frame_number = (
#         frame_text[0]
#         if frame_text
#         else ""
#     )

#     payload = (
#         frame_text[1:]
#         if len(frame_text) > 1
#         else ""
#     )

#     result.update({
#         "valid":
#             received_checksum
#             == calculated_checksum,

#         "frame_number":
#             frame_number,

#         "payload":
#             payload,

#         "is_intermediate":
#             terminator == ETB,

#         "received_checksum":
#             received_checksum,

#         "calculated_checksum":
#             calculated_checksum
#     })

#     return result

def validate_astm_frame(
    frame
):

    result = {
        "valid": False,
        "frame_number": "",
        "payload": "",
        "is_intermediate": False,
        "received_checksum": "",
        "calculated_checksum": ""
    }

    if not frame.startswith(STX):
        return result

    etx_position = frame.find(ETX)
    etb_position = frame.find(ETB)

    terminator_position = -1
    terminator = None

    if etx_position >= 0:
        terminator_position = etx_position
        terminator = ETX

    if (
        etb_position >= 0
        and (
            terminator_position == -1
            or etb_position < terminator_position
        )
    ):
        terminator_position = etb_position
        terminator = ETB

    if terminator_position < 0:
        return result

    checksum_content = frame[
        1:
        terminator_position + 1
    ]

    checksum_start = (
        terminator_position + 1
    )

    checksum_end = (
        checksum_start + 2
    )

    # Need checksum + CR + LF after ETX/ETB
    if len(frame) < checksum_end + 2:
        return result

    # Roche ASTM frame must terminate:
    # ETX/ETB + CS1 + CS2 + CR + LF
    if frame[
        checksum_end:
        checksum_end + 2
    ] != CR + LF:

        print(
            "INVALID ASTM FRAME TERMINATION: "
            f"{frame[checksum_end:checksum_end + 2]!r}"
        )

        return result

    received_checksum = (
        frame[
            checksum_start:
            checksum_end
        ]
        .decode(
            "ascii",
            errors="ignore"
        )
        .upper()
    )

    calculated_checksum = (
        calculate_astm_checksum(
            checksum_content
        )
    )

    frame_text = frame[
        1:
        terminator_position
    ].decode(
        "utf-8",
        errors="ignore"
    )

    frame_number = (
        frame_text[0]
        if frame_text
        else ""
    )

    payload = (
        frame_text[1:]
        if len(frame_text) > 1
        else ""
    )

    result.update({
        "valid":
            received_checksum
            == calculated_checksum,

        "frame_number":
            frame_number,

        "payload":
            payload,

        "is_intermediate":
            terminator == ETB,

        "received_checksum":
            received_checksum,

        "calculated_checksum":
            calculated_checksum
    })

    return result


def extract_complete_frame(
    buffer
):

    stx_position = buffer.find(STX)

    if stx_position < 0:
        return None, buffer

    buffer = buffer[
        stx_position:
    ]

    etx_position = buffer.find(ETX)
    etb_position = buffer.find(ETB)

    positions = [
        position
        for position in (
            etx_position,
            etb_position
        )
        if position >= 0
    ]

    if not positions:
        return None, buffer

    terminator_position = min(
        positions
    )

    # terminator + 2 checksum chars + CR + LF
    expected_end = (
        terminator_position + 5
    )

    if len(buffer) < expected_end:
        return None, buffer

    frame = buffer[
        :expected_end
    ]

    remaining = buffer[
        expected_end:
    ]

    return (
        frame,
        remaining
    )


# ==========================================================
# ASTM MESSAGE NORMALIZATION
# ==========================================================

def normalize_astm_message(
    message
):

    if not message:
        return ""

    message = (
        message
        .replace("\x02", "")
        .replace("\x03", "")
        .replace("\x17", "")
        .replace("\x04", "")
        .replace("\n", "\r")
    )

    records = [
        record.strip()
        for record
        in message.split("\r")
        if record.strip()
    ]

    return "\r".join(
        records
    )


# ==========================================================
# ASTM MESSAGE PARSING
# ==========================================================

def parse_astm_message(
    raw_message,
    listener_port=None,
    client_ip=None
):

    raw_message = (
        normalize_astm_message(
            raw_message
        )
    )

    instrument = (
        INSTRUMENT_BY_PORT.get(
            listener_port,
            {}
        )
    )

    parsed = {
        "received_at":
            now_string(),

        "listener_port":
            listener_port,

        "client_ip":
            client_ip or "",

        "instrument_name":
            instrument.get(
                "instrument_name",
                ""
            ),

        "instrument_code":
            instrument.get(
                "instrument_code",
                ""
            ),

        "sender_name": "",
        "sender_version": "",
        "processing_id": "",

        "patient_id": "",
        "patient_name": "",

        "sample_id": "",
        "rack_no": "",
        "position_no": "",

        "order_datetime": None,

        "raw_message":
            raw_message,

        "results": [],
        "comments": [],

        "has_query": False,
        "termination_code": ""
    }

    current_sample_id = ""
    current_patient_id = ""
    current_patient_name = ""

    records = [
        record
        for record
        in raw_message.split("\r")
        if record.strip()
    ]

    print(
        f"[PORT {listener_port}] "
        f"PARSING {len(records)} "
        "ASTM RECORD(S)"
    )

    for record in records:

        print(
            f"[PORT {listener_port}] "
            f"RECORD RAW: {record!r}"
        )

        fields = record.split("|")

        record_type = (
            get_field(
                fields,
                0
            ).strip()
        )

        print(
            f"[PORT {listener_port}] "
            f"RECORD TYPE: "
            f"{record_type!r}"
        )

        # --------------------------------------------------
        # HEADER
        # --------------------------------------------------

        if record_type == "H":

            parsed["sender_name"] = (
                split_component(
                    get_field(
                        fields,
                        4
                    ),
                    0
                )
            )

            parsed["sender_version"] = (
                split_component(
                    get_field(
                        fields,
                        4
                    ),
                    1
                )
            )

            parsed["processing_id"] = (
                get_field(
                    fields,
                    11
                )
            )

        # --------------------------------------------------
        # PATIENT
        # --------------------------------------------------

        elif record_type == "P":

            current_patient_id = (
                get_field(
                    fields,
                    3
                )
                or get_field(
                    fields,
                    2
                )
            )

            patient_name_field = (
                get_field(
                    fields,
                    5
                )
            )

            if not patient_name_field:

                patient_name_field = (
                    get_field(
                        fields,
                        4
                    )
                )

            current_patient_name = (
                patient_name_field
                .replace(
                    "^",
                    " "
                )
                .strip()
            )

            parsed["patient_id"] = (
                current_patient_id
            )

            parsed["patient_name"] = (
                current_patient_name
            )

        # --------------------------------------------------
        # ORDER / SAMPLE
        # --------------------------------------------------

        elif record_type == "O":

            current_sample_id = (
                extract_astm_sample_id(
                    fields,
                    listener_port
                )
            )

            parsed["sample_id"] = (
                current_sample_id
            )

            print(
                f"[PORT {listener_port}] "
                f"SAMPLE ID EXTRACTED: "
                f"{current_sample_id!r}"
            )

            parsed["rack_no"] = (
                get_field(
                    fields,
                    20
                )
            )

            parsed["position_no"] = (
                get_field(
                    fields,
                    21
                )
            )

            order_datetime_value = (
                get_field(
                    fields,
                    6
                )
                or get_field(
                    fields,
                    22
                )
            )

            parsed["order_datetime"] = (
                parse_astm_datetime(
                    order_datetime_value
                )
            )

        # elif record_type == "O":

        #     current_sample_id = (
        #         get_field(
        #             fields,
        #             2
        #         )
        #     )

        #     if not current_sample_id:

        #         current_sample_id = (
        #             get_field(
        #                 fields,
        #                 3
        #             )
        #         )

        #     current_sample_id = (
        #         split_component(
        #             current_sample_id,
        #             0
        #         )
        #     )

        #     parsed["sample_id"] = (
        #         current_sample_id
        #     )

        #     parsed["rack_no"] = (
        #         get_field(
        #             fields,
        #             20
        #         )
        #     )

        #     parsed["position_no"] = (
        #         get_field(
        #             fields,
        #             21
        #         )
        #     )

        #     order_datetime_value = (
        #         get_field(
        #             fields,
        #             6
        #         )
        #         or get_field(
        #             fields,
        #             22
        #         )
        #     )

        #     parsed["order_datetime"] = (
        #         parse_astm_datetime(
        #             order_datetime_value
        #         )
        #     )

        # --------------------------------------------------
        # QUERY / TEST-SELECTION REQUEST
        # --------------------------------------------------

        elif record_type == "Q":

            parsed["has_query"] = True

            print(
                f"[PORT {listener_port}] "
                "QUERY / TEST-SELECTION "
                "RECORD FOUND"
            )

        # --------------------------------------------------
        # RESULT
        # --------------------------------------------------

        elif record_type == "R":

            print(
                f"[PORT {listener_port}] "
                "RESULT RECORD FOUND"
            )

            print(
                f"[PORT {listener_port}] "
                f"RESULT FIELDS: {fields}"
            )

            test_field = (
                get_field(
                    fields,
                    2
                )
            )

            test_code = (
                split_component(
                    test_field,
                    3
                )
            )

            if not test_code:

                test_code = (
                    split_component(
                        test_field,
                        0
                    )
                )

            test_name = (
                split_component(
                    test_field,
                    4
                )
            )

            if not test_name:
                test_name = test_code

            result_datetime = (
                get_field(
                    fields,
                    12
                )
                or get_field(
                    fields,
                    11
                )
            )

            row = {
                "sequence_no":
                    get_field(
                        fields,
                        1
                    ),

                "sample_id":
                    current_sample_id,

                "patient_id":
                    current_patient_id,

                "patient_name":
                    current_patient_name,

                "test_code":
                    test_code,

                "test_name":
                    test_name,

                "result_value":
                    get_field(
                        fields,
                        3
                    ),

                "result_unit":
                    get_field(
                        fields,
                        4
                    ),

                "reference_range":
                    get_field(
                        fields,
                        5
                    ),

                "abnormal_flag":
                    get_field(
                        fields,
                        6
                    ),

                "result_status":
                    get_field(
                        fields,
                        8
                    ),

                "operator_name":
                    get_field(
                        fields,
                        10
                    ),

                "result_datetime":
                    parse_astm_datetime(
                        result_datetime
                    ),

                "instrument_name":
                    parsed.get(
                        "instrument_name",
                        ""
                    ),

                "raw_result_record":
                    record
            }

            parsed["results"].append(
                row
            )

        # --------------------------------------------------
        # COMMENT
        # --------------------------------------------------

        elif record_type == "C":

            parsed["comments"].append({
                "sequence_no":
                    get_field(
                        fields,
                        1
                    ),

                "comment_source":
                    get_field(
                        fields,
                        2
                    ),

                "comment":
                    get_field(
                        fields,
                        3
                    ),

                "raw_comment_record":
                    record
            })

        # --------------------------------------------------
        # TERMINATION
        # --------------------------------------------------

        elif record_type == "L":

            parsed[
                "termination_code"
            ] = get_field(
                fields,
                2
            )

    return parsed


# ==========================================================
# QBS / ERPNEXT API
# ==========================================================

def save_single_astm_result(
    parsed,
    result
):

    payload = {

        "listener_port":
            str(
                parsed.get(
                    "listener_port"
                ) or ""
            ),

        "client_ip":
            parsed.get(
                "client_ip"
            ) or "",

        "received_at":
            parsed.get(
                "received_at"
            ),

        "instrument_name":
            result.get(
                "instrument_name"
            )
            or parsed.get(
                "instrument_name"
            )
            or "",

        "instrument_code":
            parsed.get(
                "instrument_code"
            ) or "",

        "sender_name":
            parsed.get(
                "sender_name"
            ) or "",

        "sender_version":
            parsed.get(
                "sender_version"
            ) or "",

        "patient_id":
            result.get(
                "patient_id"
            )
            or parsed.get(
                "patient_id"
            )
            or "",

        "patient_name":
            result.get(
                "patient_name"
            )
            or parsed.get(
                "patient_name"
            )
            or "",

        "sample_id":
            result.get(
                "sample_id"
            )
            or parsed.get(
                "sample_id"
            )
            or "",

        "rack_no":
            parsed.get(
                "rack_no"
            ) or "",

        "position_no":
            parsed.get(
                "position_no"
            ) or "",

        "order_datetime":
            parsed.get(
                "order_datetime"
            ),

        "raw_message":
            parsed.get(
                "raw_message"
            ) or "",

        "processing_status":
            "New",

        "sequence_no":
            result.get(
                "sequence_no"
            ) or "",

        "test_code":
            result.get(
                "test_code"
            ) or "",

        "test_name":
            result.get(
                "test_name"
            ) or "",

        "result_value":
            result.get(
                "result_value"
            ) or "",

        "result_unit":
            result.get(
                "result_unit"
            ) or "",

        "reference_range":
            result.get(
                "reference_range"
            ) or "",

        "abnormal_flag":
            result.get(
                "abnormal_flag"
            ) or "",

        "result_status":
            result.get(
                "result_status"
            ) or "",

        "operator_name":
            result.get(
                "operator_name"
            ) or "",

        "result_datetime":
            result.get(
                "result_datetime"
            ),

        "raw_result_record":
            result.get(
                "raw_result_record"
            ) or ""
    }

    print()
    print(
        "========== ASTM RESULT =========="
    )

    print(
        "Sample ID:",
        payload["sample_id"]
    )

    print(
        "Test:",
        payload["test_code"]
    )

    print(
        "Value:",
        payload["result_value"],
        payload["result_unit"]
    )

    print(
        "Instrument:",
        payload["instrument_name"]
    )

    print(
        "Listener Port:",
        payload["listener_port"]
    )

    print(
        "=================================="
    )

    response = requests.post(
        (
            f"{QBS_URL}"
            "/api/resource/"
            "ASTM Listener Result"
        ),
        headers=HEADERS,
        json=payload,
        timeout=30
    )

    print(
        "QBS HTTP STATUS:",
        response.status_code
    )

    print(
        "QBS RESPONSE:",
        response.text
    )

    response.raise_for_status()

    return response.json()


def save_all_astm_results(
    parsed
):

    results = (
        parsed.get(
            "results",
            []
        )
    )

    listener_port = (
        parsed.get(
            "listener_port"
        )
    )

    print()

    print(
        f"[PORT {listener_port}] "
        "ASTM RESULTS TO PROCESS:",
        len(results)
    )

    saved_names = []

    for index, result in enumerate(
        results,
        start=1
    ):

        (
            claimed,
            fingerprint,
            age

        ) = claim_astm_result(
            parsed,
            result
        )

        if not claimed:

            print(
                f"[PORT {listener_port}] "
                f"[{index}/{len(results)}] "
                "ASTM RESULT ALREADY RECEIVED "
                "- NOT SAVED AGAIN"
            )

            continue

        try:

            response = (
                save_single_astm_result(
                    parsed,
                    result
                )
            )

            docname = (
                response
                .get(
                    "data",
                    {}
                )
                .get(
                    "name"
                )
            )

            mark_astm_result_saved(
                fingerprint
            )

            saved_names.append(
                docname
            )

            print(
                f"[PORT {listener_port}] "
                f"[{index}/{len(results)}] "
                f"Saved in QBS: {docname} "
                f"(fingerprint="
                f"{fingerprint[:16]})"
            )

        except Exception:

            # Save failed. Let another network path or
            # retransmission retry this result.
            release_astm_result_claim(
                fingerprint
            )

            error_text = (
                traceback.format_exc()
            )

            log_error(
                (
                    "ASTM Listener Results "
                    "Save Error "
                    f"- Port {listener_port}"
                ),
                error_text
            )

    return saved_names


# ==========================================================
# ASTM TCP SERVER
# ==========================================================

class ASTMServer(
    socketserver.ThreadingTCPServer
):

    allow_reuse_address = True
    daemon_threads = True


class ASTMTCPHandler(
    socketserver.BaseRequestHandler
):

    def setup(self):

        self.listener_port = (
            self.server
            .server_address[1]
        )

        self.client_ip = (
            self.client_address[0]
        )

        self.message_parts = []

        self.transmission_started = False

        instrument = (
            INSTRUMENT_BY_PORT.get(
                self.listener_port,
                {}
            )
        )

        print(
            "\n"
            "=================================="
        )

        print(
            f"ASTM CONNECTION ON PORT "
            f"{self.listener_port}"
        )

        print(
            "Instrument:",
            instrument.get(
                "instrument_name",
                "Unknown"
            )
        )

        print(
            "Client:",
            self.client_address
        )

        print(
            "=================================="
        )


    def send_ack(self):

        self.request.sendall(
            ACK
        )

        print(
            f"[PORT {self.listener_port}] "
            "ACK SENT"
        )


    def send_nak(self):

        self.request.sendall(
            NAK
        )

        print(
            f"[PORT {self.listener_port}] "
            "NAK SENT"
        )


    def process_complete_message(
        self
    ):

        if not self.message_parts:

            print(
                f"[PORT {self.listener_port}] "
                "EOT RECEIVED WITH NO "
                "ASTM DATA FRAMES."
            )

            return

        complete_message = "".join(
            self.message_parts
        )

        complete_message = (
            normalize_astm_message(
                complete_message
            )
        )

        # Clear current transmission immediately.
        self.message_parts = []
        self.transmission_started = False

        print(
            "\n"
            "=================================="
        )

        print(
            f"COMPLETE ASTM MESSAGE "
            f"ON PORT "
            f"{self.listener_port}"
        )

        print(
            "=================================="
        )

        print(
            complete_message.replace(
                "\r",
                "\n"
            )
        )

        try:

            parsed = (
                parse_astm_message(
                    raw_message=
                        complete_message,

                    listener_port=
                        self.listener_port,

                    client_ip=
                        self.client_ip
                )
            )

            print(
                "\nSample ID:",
                parsed.get(
                    "sample_id"
                )
            )

            print(
                "Patient ID:",
                parsed.get(
                    "patient_id"
                )
            )

            print(
                "Number of Results:",
                len(
                    parsed.get(
                        "results",
                        []
                    )
                )
            )

            if not parsed.get(
                "results"
            ):

                if parsed.get(
                    "has_query"
                ):

                    print(
                        f"[PORT "
                        f"{self.listener_port}] "
                        "ASTM QUERY / "
                        "TEST-SELECTION MESSAGE "
                        "RECEIVED - "
                        "NOT SAVED TO ASTM RESULT"
                    )

                else:

                    print(
                        f"[PORT "
                        f"{self.listener_port}] "
                        "ASTM MESSAGE CONTAINS "
                        "NO RESULT RECORDS - "
                        "NOT SAVED TO ASTM RESULT"
                    )

                return

            saved_names = (
                save_all_astm_results(
                    parsed
                )
            )

            print(
                f"[PORT "
                f"{self.listener_port}] "
                f"ASTM RESULTS PROCESSED "
                f"IN QBS: {saved_names}"
            )

        except Exception:

            error_text = (
                traceback.format_exc()
            )

            log_error(
                (
                    "ASTM Message "
                    "Processing Error "
                    f"- Port "
                    f"{self.listener_port}"
                ),
                error_text
            )


    def process_frame(
        self,
        frame
    ):

        validation = (
            validate_astm_frame(
                frame
            )
        )

        print(
            f"[PORT "
            f"{self.listener_port}] "
            "ASTM FRAME"
        )

        print(
            f"[PORT "
            f"{self.listener_port}] "
            "Frame number:",
            validation.get(
                "frame_number"
            )
        )

        print(
            f"[PORT "
            f"{self.listener_port}] "
            "Received checksum:",
            validation.get(
                "received_checksum"
            )
        )

        print(
            f"[PORT "
            f"{self.listener_port}] "
            "Calculated checksum:",
            validation.get(
                "calculated_checksum"
            )
        )

        print(
            f"[PORT "
            f"{self.listener_port}] "
            "Intermediate frame:",
            validation.get(
                "is_intermediate"
            )
        )

        if not validation.get(
            "valid"
        ):

            print(
                f"[PORT "
                f"{self.listener_port}] "
                "INVALID ASTM CHECKSUM."
            )

            self.send_nak()

            return

        self.message_parts.append(
            validation.get(
                "payload",
                ""
            )
        )

        # ACK every valid ASTM frame regardless of whether
        # its business result will later prove duplicate.
        self.send_ack()


    def handle_control_character(
        self,
        control_byte
    ):

        # if control_byte == ENQ:

        #     print(
        #         f"[PORT "
        #         f"{self.listener_port}] "
        #         "ENQ RECEIVED"
        #     )

        #     self.transmission_started = True
        #     self.message_parts = []

        #     # Critical protocol response.
        #     self.send_ack()
        if control_byte == ENQ:

            print(
                f"[PORT "
                f"{self.listener_port}] "
                "ENQ RECEIVED"
            )

            # Normal ASTM establish phase:
            # Analyzer requests to become sender and
            # QBS immediately accepts receiver role.
            #
            # Do not unnecessarily destroy an existing
            # partial message if an unexpected ENQ is
            # received on the connection.
            if not self.transmission_started:

                self.message_parts = []

            else:

                print(
                    f"[PORT "
                    f"{self.listener_port}] "
                    "ENQ RECEIVED WHILE ASTM "
                    "TRANSMISSION ALREADY ACTIVE"
                )

            self.transmission_started = True

            # Critical Roche ASTM response.
            # ACK must be independent of parsing,
            # database activity and QBS API activity.
            self.send_ack()

        elif control_byte == EOT:

            print(
                f"[PORT "
                f"{self.listener_port}] "
                "EOT RECEIVED"
            )

            try:

                self.process_complete_message()

            except Exception:

                error_text = (
                    traceback.format_exc()
                )

                log_error(
                    (
                        "ASTM Message "
                        "Processing Error "
                        f"- Port "
                        f"{self.listener_port}"
                    ),
                    error_text
                )

                self.message_parts = []
                self.transmission_started = False

        elif control_byte == ACK:

            print(
                f"[PORT "
                f"{self.listener_port}] "
                "ACK RECEIVED FROM ANALYZER"
            )

        elif control_byte == NAK:

            print(
                f"[PORT "
                f"{self.listener_port}] "
                "NAK RECEIVED FROM ANALYZER"
            )


    def handle(self):

        buffer = b""

        while True:

            try:

                chunk = (
                    self.request.recv(
                        8192
                    )
                )

                if not chunk:

                    print(
                        f"[PORT "
                        f"{self.listener_port}] "
                        f"CLIENT "
                        f"{self.client_address} "
                        "DISCONNECTED"
                    )

                    break

                print(
                    f"[PORT "
                    f"{self.listener_port}] "
                    f"RX {len(chunk)} "
                    "byte(s)"
                )

                print(
                    f"[PORT "
                    f"{self.listener_port}] "
                    f"RAW: {chunk!r}"
                )

                print(
                    f"[PORT "
                    f"{self.listener_port}] "
                    f"HEX: "
                    f"{chunk.hex(' ')}"
                )

                buffer += chunk

                while buffer:

                    first_byte = (
                        buffer[:1]
                    )

                    # ----------------------------------
                    # CONTROL CHARACTERS
                    # ----------------------------------

                    if first_byte in (
                        ENQ,
                        EOT,
                        ACK,
                        NAK
                    ):

                        buffer = (
                            buffer[1:]
                        )

                        self.handle_control_character(
                            first_byte
                        )

                        continue

                    # ----------------------------------
                    # ASTM FRAME
                    # ----------------------------------

                    if first_byte == STX:

                        frame, remaining = (
                            extract_complete_frame(
                                buffer
                            )
                        )

                        if frame is None:
                            break

                        buffer = remaining

                        self.process_frame(
                            frame
                        )

                        continue

                    # ----------------------------------
                    # EMPTY / IGNORABLE CHARACTERS
                    # ----------------------------------

                    if first_byte in (
                        CR,
                        LF,
                        NULL
                    ):

                        buffer = (
                            buffer[1:]
                        )

                        continue

                    print(
                        f"[PORT "
                        f"{self.listener_port}] "
                        "DISCARDING "
                        "UNEXPECTED ASTM BYTE: "
                        f"{first_byte!r}"
                    )

                    buffer = (
                        buffer[1:]
                    )

            except ConnectionResetError:

                print(
                    f"[PORT "
                    f"{self.listener_port}] "
                    "CONNECTION RESET BY "
                    f"{self.client_address}"
                )

                break

            except Exception:

                error_text = (
                    traceback.format_exc()
                )

                log_error(
                    (
                        "ASTM Socket Error "
                        f"- Port "
                        f"{self.listener_port}"
                    ),
                    error_text
                )

                break


# ==========================================================
# START MULTIPLE ASTM LISTENERS
# ==========================================================

def run_astm_server(
    host,
    port
):

    instrument = (
        INSTRUMENT_BY_PORT.get(
            port,
            {}
        )
    )

    with ASTMServer(
        (host, port),
        ASTMTCPHandler
    ) as server:

        print(
            f"ASTM Listener started "
            f"on {host}:{port} "
            f"["
            f"{instrument.get('instrument_name', 'Unknown')}"
            f"]"
        )

        server.serve_forever()


def start_astm_listeners():

    print(
        "\n"
        "=================================="
    )

    print(
        "STARTING QBS ASTM LISTENERS V4"
    )

    print(
        "=================================="
    )

    if not QBS_URL:

        raise RuntimeError(
            "QBS_URL is not configured."
        )

    if (
        not QBS_API_KEY
        or not QBS_API_SECRET
    ):

        raise RuntimeError(
            "QBS API credentials "
            "are not configured."
        )

    server_threads = []

    for port in ASTM_LISTENER_PORTS:

        thread = threading.Thread(
            target=run_astm_server,
            args=(
                ASTM_LISTENER_HOST,
                port
            ),
            name=(
                f"ASTM-Listener-{port}"
            ),
            daemon=False
        )

        thread.start()

        server_threads.append(
            thread
        )

    print(
        "\nASTM listeners active:",
        ASTM_LISTENER_PORTS
    )

    print(
        "Result duplicate TTL:",
        ASTM_RESULT_DEDUP_TTL_SECONDS,
        "seconds"
    )

    for thread in server_threads:
        thread.join()


# ==========================================================
# MAIN
# ==========================================================

if __name__ == "__main__":
    start_astm_listeners()