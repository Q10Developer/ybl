import os
import socket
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
except Exception:
    frappe = None


# ============================================================
# CONFIGURATION
# ============================================================

load_dotenv()

HL7_LISTENER_PORTS = [
    int(p.strip())
    for p in os.getenv("HL7_LISTENER_PORTS", "56000,56001").split(",")
    if p.strip()
]

HL7_HOST = os.getenv("HL7_HOST", "0.0.0.0")

QBS_URL = os.getenv("QBS_URL", "").strip()
QBS_API_KEY = os.getenv("QBS_API_KEY", "").strip()
QBS_API_SECRET = os.getenv("QBS_API_SECRET", "").strip()

REQUEST_TIMEOUT = int(os.getenv("QBS_REQUEST_TIMEOUT", "30"))

DEDUPE_TTL_SECONDS = int(
    os.getenv("HL7_DEDUPE_TTL_SECONDS", "86400")
)


# ============================================================
# MLLP CONTROL CHARACTERS
# ============================================================

VT = b"\x0b"
FS = b"\x1c"
CR = b"\x0d"

MLLP_END = FS + CR


# ============================================================
# DEDUPE CACHE
# ============================================================

_result_cache = {}
_result_cache_lock = threading.Lock()


def cleanup_result_cache():
    now = time.time()

    expired = []

    with _result_cache_lock:
        for fingerprint, item in _result_cache.items():
            timestamp = item.get("timestamp", 0)

            if now - timestamp > DEDUPE_TTL_SECONDS:
                expired.append(fingerprint)

        for fingerprint in expired:
            _result_cache.pop(fingerprint, None)


def normalize_identity_value(value):
    if value is None:
        return ""

    return str(value).strip()


def get_hl7_result_fingerprint(result):
    identity_parts = [
        normalize_identity_value(result.get("instrument_serial")),
        normalize_identity_value(result.get("module_no")),
        normalize_identity_value(result.get("sample_barcode")),
        normalize_identity_value(result.get("test_code")),
        normalize_identity_value(result.get("observation_datetime")),
        normalize_identity_value(result.get("result_value")),
        normalize_identity_value(result.get("result_status")),
    ]

    identity = "|".join(identity_parts)

    return hashlib.sha256(
        identity.encode("utf-8", errors="replace")
    ).hexdigest()


def claim_hl7_result(fingerprint):
    cleanup_result_cache()

    now = time.time()

    with _result_cache_lock:

        existing = _result_cache.get(fingerprint)

        if existing:
            return False

        _result_cache[fingerprint] = {
            "timestamp": now,
            "status": "claimed",
        }

        return True


def mark_hl7_result_saved(fingerprint):
    with _result_cache_lock:
        if fingerprint in _result_cache:
            _result_cache[fingerprint]["status"] = "saved"
            _result_cache[fingerprint]["timestamp"] = time.time()


def release_hl7_result_claim(fingerprint):
    with _result_cache_lock:
        _result_cache.pop(fingerprint, None)


# ============================================================
# GENERAL HL7 HELPERS
# ============================================================

def get_field(fields, index):
    if index < len(fields):
        return fields[index]

    return ""


def first_component(value):
    if not value:
        return ""

    return value.split("^")[0].strip()


def get_segments(message):
    message = message.replace("\n", "\r")

    return [
        segment.strip()
        for segment in message.split("\r")
        if segment.strip()
    ]


def get_msh_fields(message):
    for segment in get_segments(message):

        if segment.startswith("MSH|"):
            return segment.split("|")

    return []


def get_message_type(message):
    fields = get_msh_fields(message)

    return get_field(fields, 8)


def get_control_id(message):
    fields = get_msh_fields(message)

    return get_field(fields, 9)


def get_message_profile(message):
    """
    Roche profile is MSH-21.

    Because Python split("|") makes "MSH" index 0,
    MSH-21 is list index 20.
    """

    fields = get_msh_fields(message)

    return get_field(fields, 20)


def timestamp_now():
    return datetime.now().strftime("%Y%m%d%H%M%S")


def generate_message_control_id():
    return "QBS" + datetime.now().strftime("%Y%m%d%H%M%S%f")


def frame_mllp(message):
    return VT + message.encode("utf-8") + FS + CR


# ============================================================
# ACK GENERATION
# ============================================================

ACK_MAP = {
    ("OUL", "R22"): "ACK^R22^ACK",
    ("OUL", "R23"): "ACK^R23^ACK",
    ("ESU", "U01"): "ACK^U01^ACK",
    ("INU", "U05"): "ACK^U05^ACK",
}


def split_message_type(message_type):
    components = message_type.split("^")

    msg = components[0] if len(components) > 0 else ""
    trigger = components[1] if len(components) > 1 else ""

    return msg, trigger


def build_roche_ack(message):
    incoming_type = get_message_type(message)
    control_id = get_control_id(message)
    profile = get_message_profile(message)

    msg, trigger = split_message_type(incoming_type)

    ack_type = ACK_MAP.get((msg, trigger))

    if not ack_type:
        return None

    response_control_id = generate_message_control_id()

    msh = (
        f"MSH|^~\\&|Host||cobas pro||"
        f"{timestamp_now()}||"
        f"{ack_type}|"
        f"{response_control_id}|"
        f"P|2.5.1||||||UNICODE UTF-8|||{profile}"
    )

    msa = f"MSA|AA|{control_id}"

    return msh + "\r" + msa + "\r"


# ============================================================
# QBP -> RSP^K11
# ============================================================

def build_roche_rsp_k11(message):
    segments = get_segments(message)

    msh_fields = None
    qpd_segment = None

    for segment in segments:

        if segment.startswith("MSH|"):
            msh_fields = segment.split("|")

        elif segment.startswith("QPD|"):
            qpd_segment = segment

    if not msh_fields or not qpd_segment:
        return None

    incoming_control_id = get_field(msh_fields, 9)

    qpd_fields = qpd_segment.split("|")

    query_name = get_field(qpd_fields, 1)
    query_tag = get_field(qpd_fields, 2)

    response_control_id = generate_message_control_id()

    msh = (
        f"MSH|^~\\&|Host||cobas pro||"
        f"{timestamp_now()}||"
        f"RSP^K11^RSP_K11|"
        f"{response_control_id}|"
        f"P|2.5.1||||||UNICODE UTF-8|||LAB-27R^ROCHE"
    )

    msa = f"MSA|AA|{incoming_control_id}"

    qak = (
        f"QAK|{query_tag}|OK|{query_name}"
    )

    return (
        msh
        + "\r"
        + msa
        + "\r"
        + qak
        + "\r"
        + qpd_segment
        + "\r"
    )


# ============================================================
# ROCHE OBX CLASSIFICATION
# ============================================================

def parse_observation_identifier(obx3):
    """
    OBX-3 format:

        identifier ^ text ^ coding-system ^
        alternate-identifier ^ alternate-text ^
        alternate-coding-system

    Roche examples:

    Normal result:
        12018^12018^99ROC^^^IHELAW

    Raw supplemental:
        11013_EFS^11013_EFS^99ROC^S_RAW^
        Raw Supplemental^IHELAW

    Other supplemental:
        PT^Pipetting_Time^99ROC^S_OTHER^
        Other Supplemental^IHELAW
    """

    components = obx3.split("^")

    return {
        "identifier":
            components[0].strip()
            if len(components) > 0 else "",

        "text":
            components[1].strip()
            if len(components) > 1 else "",

        "coding_system":
            components[2].strip()
            if len(components) > 2 else "",

        "supplemental_type":
            components[3].strip()
            if len(components) > 3 else "",

        "supplemental_text":
            components[4].strip()
            if len(components) > 4 else "",

        "alternate_coding_system":
            components[5].strip()
            if len(components) > 5 else "",
    }


# FIXING EXTRA CHARACTER EXTRACTION ISSUE
def is_reportable_numeric_observation(fields):
    """
    Patient numeric result selection.

    Required:
        OBX-2 = NM
        OBX-3.4 blank (not S_RAW / S_OTHER / S_GRAPH supplemental)
        OBX-5 holds an actual result value

    Skipped values in OBX-5:
        empty          -> no result
        ""             -> HL7 explicit null
        *******        -> Roche suppressed / masked result
    """

    if get_field(fields, 0) != "OBX":
        return False

    value_type = get_field(fields, 2).strip()

    if value_type != "NM":
        return False

    obx3 = get_field(fields, 3)

    observation = parse_observation_identifier(obx3)

    if observation["supplemental_type"]:
        return False

    # --------------------------------------------------------
    # Only keep OBXs that carry an actual result value
    # --------------------------------------------------------
    result_value = get_field(fields, 5).strip()

    if not result_value:
        return False

    if result_value == '""':
        return False

    if set(result_value) == {"*"}:
        return False

    return True

# def is_reportable_numeric_observation(fields):
#     """
#     Patient numeric result selection.

#     Required:
#         OBX-2 = NM

#     Roche supplemental observations are identified by
#     OBX-3.4 being populated, e.g.:

#         S_RAW
#         S_OTHER
#         S_GRAPH

#     A normal result has OBX-3.4 blank.

#     IMPORTANT:
#     Do NOT reject result_value == "*******".
#     Roche uses ******* for suppressed sample results.
#     """

#     if get_field(fields, 0) != "OBX":
#         return False

#     value_type = get_field(fields, 2).strip()

#     if value_type != "NM":
#         return False

#     obx3 = get_field(fields, 3)

#     observation = parse_observation_identifier(obx3)

#     if observation["supplemental_type"]:
#         return False

#     return True


# ============================================================
# INSTRUMENT PARSING
# ============================================================

def parse_instrument_field(value):
    """
    Example:

    e801^ROCHE~42A7-06^ROCHE~1^ROCHE

    Returns:

    instrument_code = e801
    instrument_serial = 42A7-06
    module_no = 1
    """

    repetitions = value.split("~")

    instrument_code = ""
    instrument_serial = ""
    module_no = ""

    if len(repetitions) > 0:
        instrument_code = first_component(repetitions[0])

    if len(repetitions) > 1:
        instrument_serial = first_component(repetitions[1])

    if len(repetitions) > 2:
        module_no = first_component(repetitions[2])

    return (
        instrument_code,
        instrument_serial,
        module_no,
    )


# ============================================================
# OUL^R22 RESULT PARSER
# ============================================================

def parse_oul_r22(message, listener_port):
    segments = get_segments(message)

    # --------------------------------------------------------
    # Message-level information
    # --------------------------------------------------------
    message_control_id = get_control_id(message)
    message_type = get_message_type(message)

    sample_barcode = ""
    rack_no = ""
    rack_position = ""

    results = []
    seen_results = set()

    for segment in segments:
        fields = segment.split("|")
        segment_type = get_field(fields, 0)

        # ----------------------------------------------------
        # SPM - SAMPLE
        # ----------------------------------------------------
        if segment_type == "SPM":
            sample_field = get_field(fields, 2)

            if sample_field:
                sample_barcode = (
                    sample_field.split("&")[0].strip()
                )

        # ----------------------------------------------------
        # SAC - SAMPLE / RACK INFORMATION
        # ----------------------------------------------------
        elif segment_type == "SAC":
            if not sample_barcode:
                sample_barcode = first_component(
                    get_field(fields, 3)
                )

            rack_no = get_field(fields, 10).strip()
            rack_position = get_field(fields, 11).strip()

        # ----------------------------------------------------
        # OBX - RESULT
        # ----------------------------------------------------
        elif segment_type == "OBX":

            if not is_reportable_numeric_observation(fields):
                continue

            observation = parse_observation_identifier(
                get_field(fields, 3)
            )

            # Old code:
            # test_code = OBX-3 identifier
            # test_name = OBX-3 text
            test_code = observation["identifier"]
            test_name = observation["text"]

            result_value = get_field(fields, 5).strip()

            unit = first_component(
                get_field(fields, 6)
            )

            abnormal_flag = first_component(
                get_field(fields, 8)
            )

            result_status = get_field(
                fields, 11
            ).strip()

            instrument_field = get_field(
                fields, 18
            )

            observation_datetime = get_field(
                fields, 19
            ).strip()

            (
                instrument_code,
                instrument_serial,
                module_no,
            ) = parse_instrument_field(
                instrument_field
            )

            # ----------------------------------------------
            # Protect against duplicate OBXs inside
            # the same HL7 message
            # ----------------------------------------------
            result_identity = (
                sample_barcode,
                test_code,
                result_value,
                instrument_serial,
                module_no,
                observation_datetime,
                result_status,
            )

            if result_identity in seen_results:
                continue

            seen_results.add(result_identity)

            # ----------------------------------------------
            # Result object
            #
            # Keep current fields as well as old fields.
            # This does NOT change your duplicate logic.
            # ----------------------------------------------
            result = {
                # Old working-code fields
                "message_control_id": message_control_id,
                "message_type": message_type,
                "sample_barcode": sample_barcode,
                "rack_no": rack_no,
                "test_code": test_code,
                "test_name": test_name,
                "result_status": result_status,
                "result_value": result_value,
                "result_flag": abnormal_flag,
                "instrument_name": instrument_code,
                "instrument_serial": instrument_serial,
                "module_no": module_no,

                # Complete original HL7 message
                "raw_message": message,

                "observation_datetime":
                    observation_datetime,

                # Current additional fields
                "listener_port": listener_port,
                "rack_position": rack_position,
                "unit": unit,
                "abnormal_flag": abnormal_flag,
                "instrument_code": instrument_code,
                "raw_obx": segment,
            }

            results.append(result)

    return results

# def parse_oul_r22(message, listener_port):
#     segments = get_segments(message)

#     sample_barcode = ""
#     rack_no = ""
#     rack_position = ""

#     results = []

#     seen_results = set()

#     for segment in segments:

#         fields = segment.split("|")

#         segment_type = get_field(fields, 0)

#         # ----------------------------------------------------
#         # SPM - SAMPLE
#         # ----------------------------------------------------

#         if segment_type == "SPM":

#             sample_field = get_field(fields, 2)

#             if sample_field:
#                 sample_barcode = (
#                     sample_field.split("&")[0].strip()
#                 )

#         # ----------------------------------------------------
#         # SAC - SAMPLE / RACK INFORMATION
#         # ----------------------------------------------------

#         elif segment_type == "SAC":

#             if not sample_barcode:
#                 sample_barcode = first_component(
#                     get_field(fields, 3)
#                 )

#             rack_no = get_field(fields, 10).strip()
#             rack_position = get_field(fields, 11).strip()

#         # ----------------------------------------------------
#         # OBX - RESULT
#         # ----------------------------------------------------

#         elif segment_type == "OBX":

#             if not is_reportable_numeric_observation(fields):
#                 continue

#             observation = parse_observation_identifier(
#                 get_field(fields, 3)
#             )

#             test_code = observation["identifier"]

#             result_value = get_field(fields, 5).strip()

#             unit = first_component(
#                 get_field(fields, 6)
#             )

#             abnormal_flag = first_component(
#                 get_field(fields, 8)
#             )

#             result_status = get_field(
#                 fields, 11
#             ).strip()

#             instrument_field = get_field(
#                 fields, 18
#             )

#             observation_datetime = get_field(
#                 fields, 19
#             ).strip()

#             (
#                 instrument_code,
#                 instrument_serial,
#                 module_no,
#             ) = parse_instrument_field(
#                 instrument_field
#             )

#             # ----------------------------------------------
#             # Protect against duplicate OBXs inside
#             # the same HL7 message
#             # ----------------------------------------------

#             result_identity = (
#                 sample_barcode,
#                 test_code,
#                 result_value,
#                 instrument_serial,
#                 module_no,
#                 observation_datetime,
#                 result_status,
#             )

#             if result_identity in seen_results:
#                 continue

#             seen_results.add(result_identity)

#             result = {
#                 "listener_port": listener_port,

#                 "sample_barcode": sample_barcode,

#                 "rack_no": rack_no,

#                 "rack_position": rack_position,

#                 "test_code": test_code,

#                 "result_value": result_value,

#                 "unit": unit,

#                 "abnormal_flag": abnormal_flag,

#                 "result_status": result_status,

#                 "instrument_code": instrument_code,

#                 "instrument_serial": instrument_serial,

#                 "module_no": module_no,

#                 "observation_datetime":
#                     observation_datetime,

#                 "raw_obx": segment,
#             }

#             results.append(result)

#     return results


# ============================================================
# ERPNext / QBS SAVE
# ============================================================

def get_api_headers():
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    if QBS_API_KEY and QBS_API_SECRET:
        headers["Authorization"] = (
            f"token {QBS_API_KEY}:{QBS_API_SECRET}"
        )

    return headers


def save_result_to_qbs(result):
    if not QBS_URL:
        print(
            "[HL7] QBS_URL not configured. "
            "Result not posted."
        )
        print(
            "[HL7] Parsed result:",
            result,
        )
        return False

    # --------------------------------------------------------
    # JSON payload matching the OLD working listener
    # --------------------------------------------------------
    payload = {
        "message_control_id":
            result.get("message_control_id", ""),

        "message_type":
            result.get("message_type", ""),

        "sample_barcode":
            result.get("sample_barcode", ""),

        "rack_no":
            result.get("rack_no", ""),

        "test_code":
            result.get("test_code", ""),

        "test_name":
            result.get("test_name", ""),

        "result_status":
            result.get("result_status", ""),

        "result_value":
            result.get("result_value", ""),

        "result_flag":
            result.get("result_flag", ""),

        "instrument_name":
            result.get("instrument_name", ""),

        "instrument_serial":
            result.get("instrument_serial", ""),

        "module_no":
            result.get("module_no", ""),

        "raw_message":
            result.get("raw_message", ""),
    }

    # --------------------------------------------------------
    # Observation datetime
    # --------------------------------------------------------
    observation_datetime = result.get(
        "observation_datetime"
    )

    if observation_datetime:
        payload["observation_datetime"] = (
            observation_datetime
        )

    # --------------------------------------------------------
    # ERPNext REST API
    # --------------------------------------------------------
    api_url = (
        f"{QBS_URL.rstrip('/')}"
        f"/api/resource/HL7 Result"
    )

    print(
        "[HL7] Posting result to:",
        api_url,
    )

    print(
        "[HL7] JSON payload:",
        payload,
    )

    response = requests.post(
        api_url,
        json=payload,
        headers=get_api_headers(),
        timeout=REQUEST_TIMEOUT,
    )

    print(
        "[HL7] QBS response:",
        response.status_code,
        response.text[:1000],
    )

    response.raise_for_status()

    return True

# def save_result_to_qbs(result):
#     if not QBS_URL:
#         print(
#             "[HL7] QBS_URL not configured. "
#             "Result not posted."
#         )

#         print(
#             "[HL7] Parsed result:",
#             result,
#         )

#         return False

#     response = requests.post(
#         f"{QBS_URL.rstrip('/')}/api/resource/HL7 Result",
#         json=result,
#         headers=get_api_headers(),
#         timeout=REQUEST_TIMEOUT,
#     )

#     print(
#         "[HL7] QBS response:",
#         response.status_code,
#         response.text[:1000],
#     )

#     response.raise_for_status()

#     return True


def process_results_async(message, listener_port):
    try:
        results = parse_oul_r22(
            message,
            listener_port,
        )

        print(
            f"[HL7:{listener_port}] "
            f"Reportable results found: "
            f"{len(results)}"
        )

        for result in results:

            fingerprint = get_hl7_result_fingerprint(
                result
            )

            print(
                f"[HL7:{listener_port}] "
                f"Result: "
                f"sample={result['sample_barcode']} "
                f"test={result['test_code']} "
                f"value={result['result_value']} "
                f"unit={result['unit']} "
                f"status={result['result_status']} "
                f"instrument={result['instrument_code']} "
                f"serial={result['instrument_serial']} "
                f"module={result['module_no']} "
                f"time={result['observation_datetime']} "
                f"fingerprint={fingerprint[:16]}"
            )

            if not claim_hl7_result(fingerprint):

                print(
                    f"[HL7:{listener_port}] "
                    f"Duplicate suppressed: "
                    f"{fingerprint[:16]}"
                )

                continue

            try:

                success = save_result_to_qbs(
                    result
                )

                if success:
                    mark_hl7_result_saved(
                        fingerprint
                    )

                    print(
                        f"[HL7:{listener_port}] "
                        f"Saved: "
                        f"{fingerprint[:16]}"
                    )

                else:
                    release_hl7_result_claim(
                        fingerprint
                    )

            except Exception:

                release_hl7_result_claim(
                    fingerprint
                )

                print(
                    f"[HL7:{listener_port}] "
                    "QBS save failed"
                )

                traceback.print_exc()

    except Exception:

        print(
            f"[HL7:{listener_port}] "
            "Result processing failed"
        )

        traceback.print_exc()


# ============================================================
# MESSAGE PROCESSING
# ============================================================

def process_hl7_message(
    message,
    connection,
    listener_port,
    client_address,
):
    message_type = get_message_type(message)

    control_id = get_control_id(message)

    print()
    print("=" * 80)

    print(
        f"[HL7:{listener_port}] "
        f"FROM {client_address}"
    )

    print(
        f"[HL7:{listener_port}] "
        f"TYPE={message_type} "
        f"CONTROL={control_id}"
    )

    print(
        f"[HL7:{listener_port}] "
        "MESSAGE:"
    )

    print(message.replace("\r", "\n"))

    print("=" * 80)

    msg, trigger = split_message_type(
        message_type
    )

    # --------------------------------------------------------
    # PATIENT RESULT
    # --------------------------------------------------------

    if msg == "OUL" and trigger == "R22":

        ack = build_roche_ack(message)

        if ack:

            connection.sendall(
                frame_mllp(ack)
            )

            print(
                f"[HL7:{listener_port}] "
                f"ACK sent for "
                f"CONTROL={control_id}"
            )

        # ACK FIRST.
        # Database/API processing afterwards.

        thread = threading.Thread(
            target=process_results_async,
            args=(
                message,
                listener_port,
            ),
            daemon=True,
        )

        thread.start()

        return

    # --------------------------------------------------------
    # QBP TEST SELECTION INQUIRY
    # --------------------------------------------------------

    if msg == "QBP" and trigger == "Q11":

        rsp = build_roche_rsp_k11(message)

        if rsp:

            connection.sendall(
                frame_mllp(rsp)
            )

            print(
                f"[HL7:{listener_port}] "
                f"RSP^K11 sent for "
                f"CONTROL={control_id}"
            )

        return

    # --------------------------------------------------------
    # OTHER SUPPORTED ROCHE MESSAGES
    # --------------------------------------------------------

    ack = build_roche_ack(message)

    if ack:

        connection.sendall(
            frame_mllp(ack)
        )

        print(
            f"[HL7:{listener_port}] "
            f"ACK sent for "
            f"{message_type} "
            f"CONTROL={control_id}"
        )

        return

    # --------------------------------------------------------
    # INCOMING ACK
    # --------------------------------------------------------

    if msg == "ACK":

        print(
            f"[HL7:{listener_port}] "
            "Incoming ACK - no response required"
        )

        return

    print(
        f"[HL7:{listener_port}] "
        f"Unsupported message type: "
        f"{message_type}"
    )


# ============================================================
# TCP / MLLP HANDLER
# ============================================================

class HL7Handler(socketserver.BaseRequestHandler):

    def handle(self):
        listener_port = self.server.server_address[1]

        client_address = (
            f"{self.client_address[0]}:"
            f"{self.client_address[1]}"
        )

        print(
            f"[HL7:{listener_port}] "
            f"Connection from "
            f"{client_address}"
        )

        buffer = b""

        try:

            while True:

                data = self.request.recv(8192)

                if not data:

                    print(
                        f"[HL7:{listener_port}] "
                        f"Connection closed by "
                        f"{client_address}"
                    )

                    break

                buffer += data

                # ------------------------------------------
                # Extract complete MLLP frames.
                #
                # Handles:
                # - partial message across recv()
                # - multiple messages in one recv()
                # ------------------------------------------

                while True:

                    start = buffer.find(VT)

                    if start == -1:

                        # Keep buffer from growing forever
                        # if non-MLLP garbage arrives.

                        if len(buffer) > 65536:
                            buffer = b""

                        break

                    if start > 0:
                        buffer = buffer[start:]

                    end = buffer.find(
                        MLLP_END,
                        1,
                    )

                    if end == -1:
                        break

                    payload = buffer[
                        1:end
                    ]

                    buffer = buffer[
                        end + len(MLLP_END):
                    ]

                    try:

                        message = payload.decode(
                            "utf-8",
                            errors="replace",
                        )

                        process_hl7_message(
                            message,
                            self.request,
                            listener_port,
                            client_address,
                        )

                    except Exception:

                        print(
                            f"[HL7:{listener_port}] "
                            "Message processing error"
                        )

                        traceback.print_exc()

        except (
            ConnectionResetError,
            BrokenPipeError,
        ) as exc:

            print(
                f"[HL7:{listener_port}] "
                f"Connection terminated: "
                f"{exc}"
            )

        except Exception:

            print(
                f"[HL7:{listener_port}] "
                "Connection handler error"
            )

            traceback.print_exc()


# ============================================================
# TCP SERVER
# ============================================================

class ThreadingHL7Server(
    socketserver.ThreadingMixIn,
    socketserver.TCPServer,
):
    allow_reuse_address = True
    daemon_threads = True


# ============================================================
# START LISTENERS
# ============================================================

def start_listener(port):

    server = ThreadingHL7Server(
        (HL7_HOST, port),
        HL7Handler,
    )

    print(
        f"[HL7] Listening on "
        f"{HL7_HOST}:{port}"
    )

    server.serve_forever()


def main():

    print(
        "[HL7] Roche cobas pro "
        "HL7 Listener starting"
    )

    print(
        "[HL7] Ports:",
        HL7_LISTENER_PORTS,
    )

    threads = []

    for port in HL7_LISTENER_PORTS:

        thread = threading.Thread(
            target=start_listener,
            args=(port,),
            daemon=False,
        )

        thread.start()

        threads.append(thread)

    for thread in threads:
        thread.join()


if __name__ == "__main__":
    main()