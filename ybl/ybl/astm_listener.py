# astm_new.py OLD WORKING VERSION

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

# Duplicate messages arriving through the two network paths
# normally arrive virtually simultaneously.
DUPLICATE_WINDOW_SECONDS = float(
    os.getenv(
        "ASTM_DUPLICATE_WINDOW_SECONDS",
        "10"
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
# DUPLICATE MESSAGE CACHE
# ==========================================================

duplicate_cache = {}
duplicate_cache_lock = threading.Lock()


def message_fingerprint(
    listener_port,
    message
):
    """
    Fingerprint deliberately excludes client IP.

    This allows identical messages arriving on the same
    listener port through two different network paths/IPs
    to be recognised as duplicates.
    """

    normalized = normalize_astm_message(
        message
    )

    value = (
        f"{listener_port}|{normalized}"
    ).encode(
        "utf-8",
        errors="ignore"
    )

    return hashlib.sha256(
        value
    ).hexdigest()[:16]


def claim_message(
    listener_port,
    message,
    client_ip
):
    """
    Atomically claim a message.

    Returns:
        (True, fingerprint, None)
            -> this handler owns the message

        (False, fingerprint, age)
            -> duplicate; another handler already claimed it
    """

    fingerprint = message_fingerprint(
        listener_port,
        message
    )

    now = time.monotonic()

    with duplicate_cache_lock:

        # Clean old entries
        expired = [
            key
            for key, entry
            in duplicate_cache.items()
            if (
                now - entry["time"]
                > DUPLICATE_WINDOW_SECONDS
            )
        ]

        for key in expired:
            duplicate_cache.pop(
                key,
                None
            )

        existing = duplicate_cache.get(
            fingerprint
        )

        if existing:

            age = (
                now
                - existing["time"]
            )

            if age <= DUPLICATE_WINDOW_SECONDS:

                print(
                    f"[PORT {listener_port}] "
                    "DUPLICATE ASTM MESSAGE "
                    "SUPPRESSED "
                    f"(fingerprint={fingerprint}, "
                    f"first seen {age:.3f}s ago, "
                    f"first_client_ip="
                    f"{existing.get('client_ip')}, "
                    f"duplicate_client_ip="
                    f"{client_ip})"
                )

                return (
                    False,
                    fingerprint,
                    age
                )

        # IMPORTANT:
        # Claim before HTTP POST.
        # This prevents two simultaneous handlers
        # from both saving the same message.
        duplicate_cache[fingerprint] = {
            "time": now,
            "client_ip": client_ip
        }

        return (
            True,
            fingerprint,
            None
        )


def release_message_claim(
    fingerprint
):
    """
    If processing/QBS save fails, remove the claim so that
    a retransmission can be processed again.
    """

    with duplicate_cache_lock:
        duplicate_cache.pop(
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
    print(
        f"\n{title}"
    )

    print(
        error_text
    )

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

    parts = str(
        value
    ).split("^")

    if len(parts) > index:
        return parts[index].strip()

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

    value = str(
        value
    ).strip()

    formats = [
        ("%Y%m%d%H%M%S", 14),
        ("%Y%m%d%H%M", 12),
        ("%Y%m%d", 8)
    ]

    for (
        date_format,
        length
    ) in formats:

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

    etx_position = frame.find(
        ETX
    )

    etb_position = frame.find(
        ETB
    )

    terminator_position = -1
    terminator = None

    if etx_position >= 0:
        terminator_position = (
            etx_position
        )
        terminator = ETX

    if (
        etb_position >= 0
        and (
            terminator_position == -1
            or etb_position
            < terminator_position
        )
    ):
        terminator_position = (
            etb_position
        )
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

    if len(frame) < checksum_end:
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
    stx_position = buffer.find(
        STX
    )

    if stx_position < 0:
        return None, buffer

    buffer = buffer[
        stx_position:
    ]

    etx_position = buffer.find(
        ETX
    )

    etb_position = buffer.find(
        ETB
    )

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

        record_type = get_field(
            fields,
            0
        ).strip()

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
                get_field(
                    fields,
                    2
                )
            )

            if not current_sample_id:
                current_sample_id = (
                    get_field(
                        fields,
                        3
                    )
                )

            current_sample_id = (
                split_component(
                    current_sample_id,
                    0
                )
            )

            parsed["sample_id"] = (
                current_sample_id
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
                test_name = (
                    test_code
                )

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

                # Keep the physical analyzer identity
                # determined by listener port.
                #
                # Values such as P1/E1 in the Roche R
                # record are module identifiers and
                # should not replace the mapped analyzer.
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
    """
    Saves ONE test result as ONE flat ASTM Listener Results document.

    Mirrors save_single_hl7_result() in the HL7 listener:
    no child table, one document per reportable result.
    """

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
            ) or parsed.get(
                "instrument_name"
            ) or "",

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
            ) or parsed.get(
                "patient_id"
            ) or "",

        "patient_name":
            result.get(
                "patient_name"
            ) or parsed.get(
                "patient_name"
            ) or "",

        "sample_id":
            result.get(
                "sample_id"
            ) or parsed.get(
                "sample_id"
            ) or "",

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
        f"{QBS_URL}/api/resource/ASTM Listener Result",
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
    """
    Saves every reportable result in the parsed ASTM message
    as its own separate ASTM Listener Results document.

    Mirrors save_all_results_async() in the HL7 listener:
    each result is saved independently, and one failing
    result does not stop the others from being saved.
    """

    results = parsed.get(
        "results",
        []
    )

    listener_port = parsed.get(
        "listener_port"
    )

    print()
    print(
        f"[PORT {listener_port}] "
        "ASTM RESULTS TO SAVE:",
        len(results)
    )

    saved_names = []

    for index, result in enumerate(
        results,
        start=1
    ):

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

            saved_names.append(
                docname
            )

            print(
                f"[PORT {listener_port}] "
                f"[{index}/{len(results)}] "
                f"Saved in QBS:",
                docname
            )

        except Exception:

            error_text = (
                traceback.format_exc()
            )

            log_error(
                (
                    "ASTM Listener Results Save Error "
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

        # Clear the current transmission immediately.
        # This protects against repeated EOTs.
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

        # --------------------------------------------------
        # DUPLICATE SUPPRESSION
        # --------------------------------------------------

        claimed, fingerprint, _ = (
            claim_message(
                self.listener_port,
                complete_message,
                self.client_ip
            )
        )

        if not claimed:
            return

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

            # ----------------------------------------------
            # IMPORTANT:
            # Q / TSREQ messages are analyzer requests,
            # not test results.
            #
            # Do not create empty ASTM Listener Results documents.
            # ----------------------------------------------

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
                        "NOT SAVED TO "
                        "ASTM RESULT "
                        f"(fingerprint="
                        f"{fingerprint})"
                    )

                else:

                    print(
                        f"[PORT "
                        f"{self.listener_port}] "
                        "ASTM MESSAGE CONTAINS "
                        "NO RESULT RECORDS - "
                        "NOT SAVED TO "
                        "ASTM RESULT "
                        f"(fingerprint="
                        f"{fingerprint})"
                    )

                return

            # ----------------------------------------------
            # RESULT MESSAGE
            #
            # One separate ASTM Listener Results document is created
            # per reportable test result (no child table),
            # the same way the HL7 listener saves each
            # result as its own HL7 Result document.
            # ----------------------------------------------

            saved_names = (
                save_all_astm_results(
                    parsed
                )
            )

            print(
                f"[PORT "
                f"{self.listener_port}] "
                f"ASTM RESULTS SAVED "
                f"IN QBS: {saved_names} "
                f"(fingerprint="
                f"{fingerprint})"
            )

        except Exception:

            # If processing failed, allow an ASTM
            # retransmission to be processed.
            release_message_claim(
                fingerprint
            )

            raise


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

        self.send_ack()


    def handle_control_character(
        self,
        control_byte
    ):

        if control_byte == ENQ:

            print(
                f"[PORT "
                f"{self.listener_port}] "
                "ENQ RECEIVED"
            )

            self.transmission_started = True

            self.message_parts = []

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
                "ACK RECEIVED "
                "FROM ANALYZER"
            )

        elif control_byte == NAK:

            print(
                f"[PORT "
                f"{self.listener_port}] "
                "NAK RECEIVED "
                "FROM ANALYZER"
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
        "STARTING QBS ASTM LISTENERS V3"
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
        "Duplicate suppression window:",
        DUPLICATE_WINDOW_SECONDS,
        "seconds"
    )

    for thread in server_threads:
        thread.join()


# ==========================================================
# MAIN
# ==========================================================

if __name__ == "__main__":
    start_astm_listeners()