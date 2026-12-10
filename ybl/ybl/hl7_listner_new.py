#!/usr/bin/env python3
# hl7_dual_port.py OLD WORKING VERSION

import frappe

from datetime import datetime

import os
import socket
import socketserver
import threading
import requests
import traceback
import hashlib
import time

from dotenv import load_dotenv


# ==========================================================
# ENVIRONMENT
# ==========================================================

load_dotenv()

QBS_URL = os.getenv("QBS_URL", "").rstrip("/")
QBS_API_KEY = os.getenv("QBS_API_KEY", "")
QBS_API_SECRET = os.getenv("QBS_API_SECRET", "")

LISTENER_HOST = os.getenv(
    "LISTENER_HOST",
    "0.0.0.0"
)

#
# Backward compatible:
#
# Existing setup can continue using:
#
# LISTENER_PORT=56000
#
# OR later:
#
# LISTENER_PORTS=56000,56001
#

ports_from_env = os.getenv(
    "LISTENER_PORTS",
    ""
).strip()

if ports_from_env:

    LISTENER_PORTS = [
        int(x.strip())
        for x in ports_from_env.split(",")
        if x.strip()
    ]

else:

    LISTENER_PORTS = [
        int(
            os.getenv(
                "LISTENER_PORT",
                "56000"
            )
        )
    ]


HEADERS = {

    "Authorization":
        f"token "
        f"{QBS_API_KEY}:"
        f"{QBS_API_SECRET}",

    "Content-Type":
        "application/json",

    "Accept":
        "application/json",
}


QBS_TIMEOUT_SECONDS = 15


# ==========================================================
# DUPLICATE PROTECTION
# ==========================================================

DEDUP_TTL_SECONDS = 900

DEDUP_LOCK = threading.Lock()

DEDUP_CACHE = {}


# ==========================================================
# GENERAL HELPERS
# ==========================================================

def get_field(
    fields,
    index,
    default=""
):

    try:

        return fields[index]

    except Exception:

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

        return (
            parts[index]
            .strip()
        )

    return ""


def clean_hl7_value(
    value
):

    if value is None:

        return ""

    value = str(
        value
    ).strip()

    #
    # HL7 explicit NULL
    #

    if value == '""':

        return ""

    return value


# ==========================================================
# ROCHE DATETIME
# ==========================================================

def parse_roche_datetime(
    value
):

    if not value:

        return None

    value = str(
        value
    ).strip()

    #
    # Example:
    #
    # 20260821132026+0900
    #

    if "+" in value:

        value = (
            value
            .split("+")[0]
        )

    if "-" in value[8:]:

        value = (
            value
            .split("-")[0]
        )

    try:

        if len(value) >= 14:

            return datetime.strptime(
                value[:14],
                "%Y%m%d%H%M%S"
            )

        elif len(value) >= 8:

            return datetime.strptime(
                value[:8],
                "%Y%m%d"
            )

    except Exception:

        return None

    return None


# ==========================================================
# CLEAN HL7 MESSAGE
# ==========================================================

def clean_hl7_message(
    raw_message
):

    if not raw_message:

        return ""

    msg = str(
        raw_message
    )

    #
    # Remove MLLP controls if accidentally present
    #

    msg = (
        msg
        .replace("\x0b", "")
        .replace("\x1c", "")
    )

    #
    # Normalise segment delimiters
    #

    msg = msg.replace(
        "\\r",
        "\r"
    )

    msg = msg.replace(
        "\r\n",
        "\r"
    )

    msg = msg.replace(
        "\n",
        "\r"
    )

    segments = [

        segment.strip()

        for segment
        in msg.split("\r")

        if segment.strip()
    ]

    return "\r".join(
        segments
    )


# ==========================================================
# MSH PARSING
# ==========================================================

def get_msh_fields(
    message
):

    for segment in message.split(
        "\r"
    ):

        if not segment.startswith(
            "MSH|"
        ):
            continue

        fields = (
            segment.split("|")
        )

        return {

            "sending_application":
                get_field(
                    fields,
                    2
                ),

            "sending_facility":
                get_field(
                    fields,
                    3
                ),

            "receiving_application":
                get_field(
                    fields,
                    4
                ),

            "receiving_facility":
                get_field(
                    fields,
                    5
                ),

            "message_datetime":
                get_field(
                    fields,
                    6
                ),

            "message_type":
                get_field(
                    fields,
                    8
                ),

            "message_control_id":
                get_field(
                    fields,
                    9
                ),

            "processing_id":
                get_field(
                    fields,
                    10
                ) or "P",

            "version":
                get_field(
                    fields,
                    11
                ) or "2.5.1",

            "character_set":
                get_field(
                    fields,
                    17
                ) or "UNICODE UTF-8",

            #
            # MSH-21
            #
            "message_profile":
                get_field(
                    fields,
                    20
                ),
        }

    raise ValueError(
        "MSH segment not found"
    )


def base_message_type(
    message_type
):

    parts = str(
        message_type or ""
    ).split("^")

    if len(parts) >= 2:

        return (
            parts[0]
            + "^"
            + parts[1]
        )

    return str(
        message_type or ""
    )


# ==========================================================
# ROCHE INSTRUMENT
# ==========================================================

def parse_instrument(
    value
):

    result = {

        "instrument_name": "",

        "instrument_serial": "",

        "module_no": "",
    }

    if not value:

        return result

    #
    # Example:
    #
    # e801^ROCHE~42A7-06^ROCHE~1^ROCHE
    #

    parts = value.split("~")

    if len(parts) >= 1:

        result[
            "instrument_name"
        ] = split_component(
            parts[0],
            0
        )

    if len(parts) >= 2:

        result[
            "instrument_serial"
        ] = split_component(
            parts[1],
            0
        )

    if len(parts) >= 3:

        result[
            "module_no"
        ] = split_component(
            parts[2],
            0
        )

    return result


# ==========================================================
# SAMPLE / RACK INFORMATION
# ==========================================================

def parse_sample_information(
    segments
):

    sample_barcode = ""

    rack_no = ""

    position_no = ""

    for segment in segments:

        fields = (
            segment.split("|")
        )

        seg_type = get_field(
            fields,
            0
        )

        # --------------------------------------------------
        # SPM
        # --------------------------------------------------

        if seg_type == "SPM":

            sample = get_field(
                fields,
                2
            )

            #
            # Example:
            #
            # 26HCV00059&BARCODE
            #

            if sample:

                sample_barcode = (
                    sample
                    .split("&")[0]
                    .strip()
                )

        # --------------------------------------------------
        # SAC
        # --------------------------------------------------

        elif seg_type == "SAC":

            sac_sample = get_field(
                fields,
                3
            )

            if (
                sac_sample
                and not sample_barcode
            ):

                sample_barcode = (
                    split_component(
                        sac_sample,
                        0
                    )
                    .split("&")[0]
                    .strip()
                )

            #
            # From actual Roche messages:
            #
            # SAC-10 = rack
            # SAC-11 = position
            #

            rack_no = get_field(
                fields,
                10
            )

            position_no = get_field(
                fields,
                11
            )

    return {

        "sample_barcode":
            sample_barcode,

        "rack_no":
            rack_no,

        "position_no":
            position_no,
    }


# ==========================================================
# OBX IDENTIFIER
# ==========================================================

def parse_observation_identifier(
    value
):

    parts = str(
        value or ""
    ).split("^")

    return {

        "code":
            (
                parts[0].strip()
                if len(parts) > 0
                else ""
            ),

        "name":
            (
                parts[1].strip()
                if len(parts) > 1
                else ""
            ),

        "coding_system":
            (
                parts[2].strip()
                if len(parts) > 2
                else ""
            ),

        #
        # Examples:
        #
        # S_RAW
        # S_OTHER
        # S_GRAPH
        #

        "supplemental_type":
            (
                parts[3]
                .strip()
                .upper()

                if len(parts) > 3
                else ""
            ),
    }


# ==========================================================
# ROCHE SUPPLEMENTAL / RAW FILTER
# ==========================================================

def is_roche_supplemental(
    observation
):

    supplemental_type = (
        observation.get(
            "supplemental_type",
            ""
        )
        .upper()
    )

    #
    # Roche supplemental categories
    #

    if supplemental_type in (

        "S_RAW",
        "S_OTHER",
        "S_GRAPH",

    ):

        return True

    code = (
        observation.get(
            "code",
            ""
        )
        .upper()
    )

    #
    # Explicit protection based on actual
    # e801 traffic received today.
    #

    raw_suffixes = (

        "_EFS",
        "_EFV",
        "_EFC",
        "_PMT",

    )

    if code.endswith(
        raw_suffixes
    ):

        return True

    #
    # Supplemental identifiers seen in
    # actual Roche messages.
    #

    supplemental_codes = {

        "PT",

        "CALIBRATIONID",

        "QCTID",

        "QCSTATE",

        "COMBID",

        "TR_TECHNICALLIMIT",

        "TR_REPEATLIMIT",

        "TR_EXPECTEDVALUES",

    }

    if code in supplemental_codes:

        return True

    return False


# ==========================================================
# REPORTABLE VALUE CHECK
# ==========================================================

def is_reportable_value(
    value
):

    value = clean_hl7_value(
        value
    )

    if not value:

        return False

    #
    # Roche suppressed result
    #

    if value.replace(
        "*",
        ""
    ) == "":

        return False

    return True


# ==========================================================
# PARSE OUL RESULTS
#
# IMPORTANT:
#
# RETURNS MULTIPLE RESULTS.
#
# One incoming OUL may contain multiple OBR / OBX
# reportable test results.
#
# Each result will become one ERPNext HL7 Result document.
# ==========================================================

def parse_roche_oul_results(
    raw_message
):

    message = clean_hl7_message(
        raw_message
    )

    segments = [

        segment

        for segment
        in message.split("\r")

        if segment.strip()
    ]

    msh = get_msh_fields(
        message
    )

    sample_info = (
        parse_sample_information(
            segments
        )
    )

    results = []

    current_obr_code = ""

    current_obr_name = ""

    current_obr_number = ""

    seen_results = set()

    for segment in segments:

        fields = (
            segment.split("|")
        )

        seg_type = get_field(
            fields,
            0
        )

        # ==================================================
        # OBR
        # ==================================================

        if seg_type == "OBR":

            current_obr_number = (
                get_field(
                    fields,
                    1
                )
            )

            obr_identifier = (
                get_field(
                    fields,
                    4
                )
            )

            current_obr_code = (
                split_component(
                    obr_identifier,
                    0
                )
            )

            current_obr_name = (
                split_component(
                    obr_identifier,
                    1
                )
            )

            if not current_obr_name:

                current_obr_name = (
                    current_obr_code
                )

            continue

        # ==================================================
        # ONLY OBX
        # ==================================================

        if seg_type != "OBX":

            continue

        obx_no = get_field(
            fields,
            1
        )

        value_type = (
            get_field(
                fields,
                2
            )
            .upper()
        )

        obs_identifier_raw = (
            get_field(
                fields,
                3
            )
        )

        obs_value = (
            clean_hl7_value(
                get_field(
                    fields,
                    5
                )
            )
        )

        abnormal_flag_raw = (
            get_field(
                fields,
                8
            )
        )

        result_status = (
            get_field(
                fields,
                11
            )
        )

        instrument_raw = (
            get_field(
                fields,
                18
            )
        )

        observation_datetime_raw = (
            get_field(
                fields,
                19
            )
        )

        observation = (
            parse_observation_identifier(
                obs_identifier_raw
            )
        )

        obs_code = (
            observation.get(
                "code",
                ""
            )
        )

        obs_name = (
            observation.get(
                "name",
                ""
            )
        )

        # ==================================================
        # FILTER RAW / SUPPLEMENTAL
        # ==================================================

        if is_roche_supplemental(
            observation
        ):

            continue

        # ==================================================
        # RESULT MUST HAVE VALUE
        # ==================================================

        if not is_reportable_value(
            obs_value
        ):

            continue

        # ==================================================
        # PRIMARY REPORTABLE RESULTS
        #
        # Roche actual numeric laboratory results are NM.
        #
        # CE rows are interpretation / coded results and are
        # not saved as the numeric laboratory result.
        # ==================================================

        if value_type != "NM":

            continue

        # ==================================================
        # TEST CODE
        # ==================================================

        test_code = (
            obs_code
            or current_obr_code
        )

        test_name = (
            obs_name
            or test_code
            or current_obr_name
        )

        if not test_code:

            continue

        instrument = (
            parse_instrument(
                instrument_raw
            )
        )

        observation_datetime = (
            parse_roche_datetime(
                observation_datetime_raw
            )
        )

        result_flag = (
            split_component(
                abnormal_flag_raw,
                0
            )
        )

        # ==================================================
        # DUPLICATE OBX PROTECTION WITHIN SAME MESSAGE
        # ==================================================

        unique_key = (

            current_obr_number,

            test_code,

            obs_value,

            instrument.get(
                "instrument_serial",
                ""
            ),

            instrument.get(
                "module_no",
                ""
            ),

            observation_datetime_raw,

        )

        if unique_key in seen_results:

            continue

        seen_results.add(
            unique_key
        )

        result = {

            "message_control_id":
                msh.get(
                    "message_control_id",
                    ""
                ),

            "message_type":
                msh.get(
                    "message_type",
                    ""
                ),

            "sample_barcode":
                sample_info.get(
                    "sample_barcode",
                    ""
                ),

            "rack_no":
                sample_info.get(
                    "rack_no",
                    ""
                ),

            #
            # IMPORTANT:
            #
            # HL7 Result DocType you showed is FLAT.
            #

            "test_code":
                test_code,

            "test_name":
                test_name,

            "result_status":
                result_status,

            "result_value":
                obs_value,

            "result_flag":
                result_flag,

            "instrument_name":
                instrument.get(
                    "instrument_name",
                    ""
                ),

            "instrument_serial":
                instrument.get(
                    "instrument_serial",
                    ""
                ),

            "module_no":
                instrument.get(
                    "module_no",
                    ""
                ),

            "observation_datetime":
                observation_datetime,

            "raw_message":
                message,

            #
            # Logging only
            #

            "_obr_code":
                current_obr_code,

            "_obx_no":
                obx_no,

            "_raw_obx":
                segment,
        }

        results.append(
            result
        )

    return {

        "msh":
            msh,

        "sample_info":
            sample_info,

        "results":
            results,

        "raw_message":
            message,
    }


# ==========================================================
# DUPLICATE MESSAGE
# ==========================================================

def get_message_fingerprint(
    message
):

    return hashlib.sha256(

        message.encode(
            "utf-8",
            errors="replace"
        )

    ).hexdigest()


def is_duplicate_message(
    message
):

    fingerprint = (
        get_message_fingerprint(
            message
        )
    )

    now = time.time()

    with DEDUP_LOCK:

        expired_keys = [

            key

            for key, timestamp
            in DEDUP_CACHE.items()

            if (
                now - timestamp
            ) > DEDUP_TTL_SECONDS
        ]

        for key in expired_keys:

            DEDUP_CACHE.pop(
                key,
                None
            )

        if fingerprint in DEDUP_CACHE:

            age = (
                now
                - DEDUP_CACHE[
                    fingerprint
                ]
            )

            return (
                True,
                fingerprint,
                age
            )

        DEDUP_CACHE[
            fingerprint
        ] = now

    return (
        False,
        fingerprint,
        0
    )


# ==========================================================
# ACK CONFIGURATION
# ==========================================================

ACK_TYPE_MAP = {

    "OUL^R22":
        "ACK^R22^ACK",

    "OUL^R23":
        "ACK^R23^ACK",

    "ESU^U01":
        "ACK^U01^ACK",

    "INU^U05":
        "ACK^U05^ACK",

    "EAC^U07":
        "ACK^U07^ACK",
}


# ==========================================================
# GENERATE HOST MESSAGE CONTROL ID
# ==========================================================

def generate_ack_control_id():

    return (

        "QBS"

        + datetime.now().strftime(
            "%Y%m%d%H%M%S%f"
        )
    )


# ==========================================================
# CREATE ROCHE ACK
# ==========================================================

def create_hl7_ack(
    received_message,
    acknowledgement_code="AA"
):

    msh = get_msh_fields(
        received_message
    )

    incoming_base_type = (
        base_message_type(
            msh.get(
                "message_type",
                ""
            )
        )
    )

    ack_type = (
        ACK_TYPE_MAP.get(
            incoming_base_type
        )
    )

    if not ack_type:

        raise ValueError(
            "No ACK mapping for "
            f"{incoming_base_type}"
        )

    original_control_id = (
        msh.get(
            "message_control_id",
            ""
        )
    )

    ack_control_id = (
        generate_ack_control_id()
    )

    timestamp = (
        datetime.now().strftime(
            "%Y%m%d%H%M%S"
        )
    )

    #
    # ACK reverses applications:
    #
    # Incoming:
    #
    # cobas pro -> Host
    #
    # ACK:
    #
    # Host -> cobas pro
    #

    sending_application = (
        msh.get(
            "receiving_application",
            ""
        )
        or "Host"
    )

    sending_facility = (
        msh.get(
            "receiving_facility",
            ""
        )
    )

    receiving_application = (
        msh.get(
            "sending_application",
            ""
        )
        or "cobas pro"
    )

    receiving_facility = (
        msh.get(
            "sending_facility",
            ""
        )
    )

    processing_id = (
        msh.get(
            "processing_id",
            ""
        )
        or "P"
    )

    version = (
        msh.get(
            "version",
            ""
        )
        or "2.5.1"
    )

    character_set = (
        msh.get(
            "character_set",
            ""
        )
        or "UNICODE UTF-8"
    )

    message_profile = (
        msh.get(
            "message_profile",
            ""
        )
    )

    #
    # MSH fields
    #
    # 15 + 16 intentionally blank.
    #
    # MSH-21 profile copied from Roche message.
    #

    ack_fields = [

        "MSH",

        "^~\\&",

        sending_application,

        sending_facility,

        receiving_application,

        receiving_facility,

        timestamp,

        "",

        ack_type,

        ack_control_id,

        processing_id,

        version,

        "",

        "",

        "",

        "",

        "",

        character_set,

        "",

        "",

        message_profile,
    ]

    ack_text = (

        "|".join(
            ack_fields
        )

        + "\r"

        + (
            f"MSA|"
            f"{acknowledgement_code}|"
            f"{original_control_id}"
        )

        + "\r"
    )

    #
    # MLLP:
    #
    # VT + message + FS + CR
    #

    ack_bytes = (

        b"\x0b"

        + ack_text.encode(
            "utf-8",
            errors="replace"
        )

        + b"\x1c\x0d"
    )

    return (
        ack_bytes,
        ack_text,
        ack_control_id,
        original_control_id
    )


# ==========================================================
# SAVE ONE RESULT TO ERPNEXT
# ==========================================================

def save_single_hl7_result(
    result
):

    #
    # EXACTLY matches the fields visible in
    # the actual HL7 Result DocType.
    #

    payload = {

        "message_control_id":
            result.get(
                "message_control_id",
                ""
            ),

        "message_type":
            result.get(
                "message_type",
                ""
            ),

        "sample_barcode":
            result.get(
                "sample_barcode",
                ""
            ),

        "rack_no":
            result.get(
                "rack_no",
                ""
            ),

        "test_code":
            result.get(
                "test_code",
                ""
            ),

        "test_name":
            result.get(
                "test_name",
                ""
            ),

        "result_status":
            result.get(
                "result_status",
                ""
            ),

        "result_value":
            result.get(
                "result_value",
                ""
            ),

        "result_flag":
            result.get(
                "result_flag",
                ""
            ),

        "instrument_name":
            result.get(
                "instrument_name",
                ""
            ),

        "instrument_serial":
            result.get(
                "instrument_serial",
                ""
            ),

        "module_no":
            result.get(
                "module_no",
                ""
            ),

        "raw_message":
            result.get(
                "raw_message",
                ""
            ),
    }

    observation_datetime = (
        result.get(
            "observation_datetime"
        )
    )

    if observation_datetime:

        payload[
            "observation_datetime"
        ] = (
            observation_datetime
            .strftime(
                "%Y-%m-%d %H:%M:%S"
            )
        )

    print()
    print(
        "========== ROCHE RESULT =========="
    )

    print(
        "Sample Barcode:",
        payload[
            "sample_barcode"
        ]
    )

    print(
        "Rack:",
        payload[
            "rack_no"
        ]
    )

    print(
        "Test:",
        payload[
            "test_code"
        ]
    )

    print(
        "Value:",
        payload[
            "result_value"
        ]
    )

    print(
        "Instrument:",
        payload[
            "instrument_name"
        ]
    )

    print(
        "Serial:",
        payload[
            "instrument_serial"
        ]
    )

    print(
        "Module:",
        payload[
            "module_no"
        ]
    )

    print(
        "=================================="
    )

    response = requests.post(

        (
            f"{QBS_URL}"
            f"/api/resource/"
            f"HL7 Result"
        ),

        headers=HEADERS,

        json=payload,

        timeout=QBS_TIMEOUT_SECONDS,
    )

    print()
    print(
        "========== ERPNEXT RESPONSE =========="
    )

    print(
        "HTTP Status:",
        response.status_code
    )

    print(
        response.text
    )

    print(
        "======================================"
    )

    response.raise_for_status()

    return response.json()


# ==========================================================
# SAVE ALL REPORTABLE RESULTS
# ==========================================================

def save_all_results_async(
    parsed_message
):

    try:

        results = (
            parsed_message.get(
                "results",
                []
            )
        )

        print()
        print(
            "REPORTABLE RESULTS TO SAVE:",
            len(results)
        )

        for index, result in enumerate(
            results,
            start=1
        ):

            try:

                response = (
                    save_single_hl7_result(
                        result
                    )
                )

                print(
                    f"[{index}/"
                    f"{len(results)}] "
                    f"Saved in QBS:",
                    response
                )

            except Exception:

                error_text = (
                    traceback.format_exc()
                )

                print()
                print(
                    "ERROR SAVING "
                    "INDIVIDUAL HL7 RESULT"
                )

                print(
                    error_text
                )

                try:

                    frappe.log_error(
                        error_text,
                        (
                            "Roche HL7 Result "
                            "Save Error"
                        )
                    )

                except Exception:
                    pass

    except Exception:

        error_text = (
            traceback.format_exc()
        )

        print(
            error_text
        )

        try:

            frappe.log_error(
                error_text,
                "Roche HL7 Save Error"
            )

        except Exception:
            pass


# ==========================================================
# TCP SERVER
# ==========================================================

class HL7Server(
    socketserver.ThreadingTCPServer
):

    allow_reuse_address = True

    daemon_threads = True

    request_queue_size = 20


# ==========================================================
# TCP HANDLER
# ==========================================================

class HL7TCPHandler(
    socketserver.BaseRequestHandler
):

    #
    # MLLP
    #

    START_BLOCK = b"\x0b"

    END_BLOCK = b"\x1c\x0d"


    # ======================================================
    # CONNECTION SETUP
    # ======================================================

    def setup(self):

        try:

            self.request.setsockopt(
                socket.IPPROTO_TCP,
                socket.TCP_NODELAY,
                1
            )

        except Exception:

            pass

        listener_port = (
            self.server
            .server_address[1]
        )

        print()
        print(
            "=================================="
        )

        print(
            f"HL7 CONNECTION ON PORT "
            f"{listener_port}"
        )

        print(
            "Client:",
            self.client_address
        )

        print(
            "=================================="
        )


    # ======================================================
    # SEND ACK
    # ======================================================

    def send_ack(
        self,
        message,
        acknowledgement_code="AA"
    ):

        listener_port = (
            self.server
            .server_address[1]
        )

        (
            ack_bytes,
            ack_text,
            ack_control_id,
            original_control_id

        ) = create_hl7_ack(

            message,

            acknowledgement_code
        )

        self.request.sendall(
            ack_bytes
        )

        print()
        print(
            "========== ACK TO ROCHE =========="
        )

        print(
            ack_text.replace(
                "\r",
                "\n"
            )
        )

        print(
            "Original Roche Control ID:",
            original_control_id
        )

        print(
            "Host ACK Control ID:",
            ack_control_id
        )

        print(
            "=================================="
        )

        print(
            f"ACK SENT ON PORT "
            f"{listener_port}"
        )


    # ======================================================
    # PROCESS COMPLETE MESSAGE
    # ======================================================

    def process_message(
        self,
        message_bytes
    ):

        listener_port = (
            self.server
            .server_address[1]
        )

        raw_message = (
            message_bytes.decode(
                "utf-8",
                errors="replace"
            )
        )

        message = (
            clean_hl7_message(
                raw_message
            )
        )

        print()
        print(
            "=================================="
        )

        print(
            f"HL7 MESSAGE RECEIVED "
            f"ON PORT "
            f"{listener_port}"
        )

        print(
            "=================================="
        )

        print(
            message.replace(
                "\r",
                "\n"
            )
        )

        # ==================================================
        # MSH
        # ==================================================

        msh = get_msh_fields(
            message
        )

        message_type = (
            msh.get(
                "message_type",
                ""
            )
        )

        base_type = (
            base_message_type(
                message_type
            )
        )

        print()
        print(
            "Message Type:",
            message_type
        )

        print(
            "Control ID:",
            msh.get(
                "message_control_id",
                ""
            )
        )

        print(
            "Profile:",
            msh.get(
                "message_profile",
                ""
            )
        )

        # ==================================================
        # ACK RECEIVED FROM ROCHE
        # ==================================================

        if (
            message_type.startswith(
                "ACK"
            )
            or base_type == "ACK"
        ):

            print(
                "ACK RECEIVED FROM ROCHE "
                "- NO ACK SENT"
            )

            return

        # ==================================================
        # DUPLICATE MESSAGE
        # ==================================================

        (
            duplicate,
            fingerprint,
            age

        ) = is_duplicate_message(
            message
        )

        if duplicate:

            print()
            print(
                "DUPLICATE HL7 MESSAGE "
                "SUPPRESSED"
            )

            print(
                "Fingerprint:",
                fingerprint[:16]
            )

            print(
                "Age:",
                f"{age:.3f}s"
            )

            #
            # Important:
            # retransmission STILL receives ACK
            #

            self.send_ack(
                message,
                "AA"
            )

            return

        # ==================================================
        # OUL RESULTS
        # ==================================================

        if base_type in (

            "OUL^R22",
            "OUL^R23",

        ):

            try:

                parsed = (
                    parse_roche_oul_results(
                        message
                    )
                )

            except Exception:

                error_text = (
                    traceback.format_exc()
                )

                print(
                    error_text
                )

                #
                # Valid MSH but local parser failed.
                #
                # Send application error.
                #

                try:

                    self.send_ack(
                        message,
                        "AE"
                    )

                except Exception:
                    pass

                try:

                    frappe.log_error(
                        error_text,
                        "Roche OUL Parse Error"
                    )

                except Exception:
                    pass

                return

            results = (
                parsed.get(
                    "results",
                    []
                )
            )

            sample_info = (
                parsed.get(
                    "sample_info",
                    {}
                )
            )

            print()
            print(
                "Sample Barcode:",
                sample_info.get(
                    "sample_barcode",
                    ""
                )
            )

            print(
                "Rack:",
                sample_info.get(
                    "rack_no",
                    ""
                )
            )

            print(
                "Number of Reportable "
                "Numeric Results:",
                len(results)
            )

            for result in results:

                print(
                    "RESULT:",
                    result.get(
                        "test_code"
                    ),
                    "=",
                    result.get(
                        "result_value"
                    ),
                    "| Instrument:",
                    result.get(
                        "instrument_serial"
                    ),
                    "| Module:",
                    result.get(
                        "module_no"
                    )
                )

            #
            # CRITICAL:
            #
            # ACK ROCHE BEFORE HTTP/API SAVE.
            #
            # This removes ERPNext response latency
            # from Roche communication transaction.
            #

            self.send_ack(
                message,
                "AA"
            )

            #
            # Only save if actual result exists.
            #

            if results:

                save_thread = (
                    threading.Thread(
                        target=(
                            save_all_results_async
                        ),
                        args=(
                            parsed,
                        ),
                        daemon=True
                    )
                )

                save_thread.start()

            else:

                print()
                print(
                    "NO REPORTABLE NUMERIC "
                    "RESULTS FOUND - "
                    "NOT SAVED TO HL7 RESULT"
                )

            return

        # ==================================================
        # ESU EQUIPMENT STATUS
        # ==================================================

        if base_type == "ESU^U01":

            print()
            print(
                "ROCHE ESU EQUIPMENT STATUS "
                "MESSAGE RECEIVED"
            )

            print(
                "ACKNOWLEDGED - "
                "NOT SAVED TO HL7 RESULT"
            )

            self.send_ack(
                message,
                "AA"
            )

            return

        # ==================================================
        # INU INVENTORY
        # ==================================================

        if base_type == "INU^U05":

            print()
            print(
                "ROCHE INVENTORY MESSAGE "
                "RECEIVED"
            )

            print(
                "ACKNOWLEDGED - "
                "NOT SAVED TO HL7 RESULT"
            )

            self.send_ack(
                message,
                "AA"
            )

            return

        # ==================================================
        # EAC
        # ==================================================

        if base_type == "EAC^U07":

            print()
            print(
                "ROCHE EAC MESSAGE RECEIVED"
            )

            print(
                "ACKNOWLEDGED - "
                "NOT SAVED TO HL7 RESULT"
            )

            self.send_ack(
                message,
                "AA"
            )

            return

        # ==================================================
        # UNKNOWN MESSAGE
        # ==================================================

        print()
        print(
            "UNSUPPORTED ROCHE MESSAGE TYPE:",
            message_type
        )


    # ======================================================
    # MLLP RECEIVE LOOP
    # ======================================================

    def handle(self):

        listener_port = (
            self.server
            .server_address[1]
        )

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
                        f"Client "
                        f"{self.client_address} "
                        f"disconnected from "
                        f"port {listener_port}"
                    )

                    break

                buffer += chunk

                #
                # TCP is a byte stream.
                #
                # One recv() may contain:
                #
                # 1. partial HL7 message
                # 2. one full message
                # 3. multiple HL7 messages
                #
                # Therefore process complete MLLP blocks only.
                #

                while True:

                    start = (
                        buffer.find(
                            self.START_BLOCK
                        )
                    )

                    if start == -1:

                        #
                        # Prevent unlimited garbage buildup
                        #

                        if len(buffer) > 65536:

                            print(
                                "Discarding invalid "
                                "non-MLLP data"
                            )

                            buffer = b""

                        break

                    #
                    # Remove anything before VT
                    #

                    if start > 0:

                        buffer = (
                            buffer[start:]
                        )

                    end = (
                        buffer.find(
                            self.END_BLOCK,
                            1
                        )
                    )

                    if end == -1:

                        #
                        # Wait for more TCP data
                        #

                        break

                    #
                    # Everything between:
                    #
                    # VT ... FS CR
                    #

                    message_bytes = (
                        buffer[
                            1:end
                        ]
                    )

                    #
                    # Remove processed message
                    #

                    buffer = (
                        buffer[
                            end
                            + len(
                                self.END_BLOCK
                            ):
                        ]
                    )

                    try:

                        self.process_message(
                            message_bytes
                        )

                    except Exception:

                        error_text = (
                            traceback.format_exc()
                        )

                        print()
                        print(
                            "HL7 MESSAGE "
                            "PROCESSING ERROR"
                        )

                        print(
                            error_text
                        )

                        try:

                            frappe.log_error(
                                error_text,
                                (
                                    "Roche HL7 "
                                    "Processing Error "
                                    f"Port "
                                    f"{listener_port}"
                                )
                            )

                        except Exception:
                            pass

            except (
                ConnectionResetError,
                BrokenPipeError
            ):

                print(
                    f"Connection reset by "
                    f"{self.client_address} "
                    f"on port "
                    f"{listener_port}"
                )

                break

            except Exception:

                error_text = (
                    traceback.format_exc()
                )

                print()
                print(
                    "HL7 SOCKET ERROR"
                )

                print(
                    error_text
                )

                try:

                    frappe.log_error(
                        error_text,
                        (
                            "Roche HL7 Socket "
                            f"Error Port "
                            f"{listener_port}"
                        )
                    )

                except Exception:
                    pass

                break


# ==========================================================
# RUN ONE SERVER
# ==========================================================

def run_server(
    host,
    port
):

    server = HL7Server(
        (
            host,
            port
        ),
        HL7TCPHandler
    )

    print(
        f"HL7 Listener started on "
        f"{host}:{port}"
    )

    server.serve_forever()


# ==========================================================
# START ALL CONFIGURED LISTENERS
# ==========================================================

def start_listener():

    print()
    print(
        "======================================"
    )

    print(
        "QBS ROCHE COBAS PRO "
        "HL7 LISTENER"
    )

    print(
        "HL7 v2.5.1 / MLLP"
    )

    print(
        "======================================"
    )

    print(
        "Configured Ports:",
        LISTENER_PORTS
    )

    threads = []

    for port in LISTENER_PORTS:

        thread = (
            threading.Thread(
                target=run_server,
                args=(
                    LISTENER_HOST,
                    port
                ),
                name=(
                    f"HL7-Listener-"
                    f"{port}"
                ),
                daemon=False
            )
        )

        thread.start()

        threads.append(
            thread
        )

    print()
    print(
        "All configured HL7 "
        "listeners started."
    )

    for thread in threads:

        thread.join()


# ==========================================================
# MAIN
# ==========================================================

if __name__ == "__main__":

    start_listener()