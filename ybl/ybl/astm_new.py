"""QBS Roche ASTM listener.

Transport behavior follows the supplied listener. The intentional parsing
change is in ``extract_result_value`` and its use for R-4:

* e411 ports 4003/4004: qualitative ``-1^0.394`` -> cutoff index ``0.394``
* c311/H7600 ports 4001/4002: direct result values remain unchanged
"""

import hashlib
import os
import re
import socketserver
import threading
import time
import traceback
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

ASTM_LISTENER_HOST = os.getenv("ASTM_LISTENER_HOST", "0.0.0.0")
ASTM_LISTENER_PORTS = [
    int(port.strip())
    for port in os.getenv(
        "ASTM_LISTENER_PORTS", "4001,4002,4003,4004"
    ).split(",")
    if port.strip()
]
ASTM_RESULT_DEDUP_TTL_SECONDS = int(
    os.getenv("ASTM_RESULT_DEDUP_TTL_SECONDS", "86400")
)

HEADERS = {
    "Authorization": f"token {QBS_API_KEY}:{QBS_API_SECRET}",
    "Content-Type": "application/json",
}


# ==========================================================
# ANALYZER MAPPING
# ==========================================================

INSTRUMENT_BY_PORT = {
    4001: {
        "instrument_name": "Roche c311 #1",
        "instrument_code": "C311-01",
    },
    4002: {
        "instrument_name": "Roche c311 #2",
        "instrument_code": "C311-02",
    },
    4003: {
        "instrument_name": "Roche e411 #1",
        "instrument_code": "E411-01",
    },
    4004: {
        "instrument_name": "Roche e411 #2",
        "instrument_code": "E411-02",
    },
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
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value).strip()


def get_astm_result_fingerprint(parsed, result):
    """Fingerprint one logical result, independent of TCP/network path."""

    identity_parts = [
        normalize_identity_value(parsed.get("instrument_code")),
        normalize_identity_value(
            result.get("sample_id") or parsed.get("sample_id")
        ),
        normalize_identity_value(result.get("test_code")),
        normalize_identity_value(result.get("result_datetime")),
        # Use the analyzer's complete R-4 value when available. This keeps the
        # identity stable even though e411's displayed QBS value is the COI.
        normalize_identity_value(
            result.get("raw_result_value", result.get("result_value"))
        ),
        normalize_identity_value(result.get("result_status")),
    ]
    identity = "|".join(identity_parts)
    return hashlib.sha256(
        identity.encode("utf-8", errors="replace")
    ).hexdigest()


def cleanup_astm_result_cache(now):
    expired_keys = [
        key
        for key, entry in astm_result_cache.items()
        if now - entry["time"] > ASTM_RESULT_DEDUP_TTL_SECONDS
    ]
    for key in expired_keys:
        astm_result_cache.pop(key, None)


def claim_astm_result(parsed, result):
    fingerprint = get_astm_result_fingerprint(parsed, result)
    now = time.monotonic()
    client_ip = parsed.get("client_ip") or ""
    listener_port = parsed.get("listener_port")

    with astm_result_cache_lock:
        cleanup_astm_result_cache(now)
        existing = astm_result_cache.get(fingerprint)
        if existing:
            age = now - existing["time"]
            print(
                f"[PORT {listener_port}] DUPLICATE ASTM RESULT SUPPRESSED "
                f"(fingerprint={fingerprint[:16]}, age={age:.3f}s, "
                f"first_client_ip={existing.get('client_ip')}, "
                f"duplicate_client_ip={client_ip})"
            )
            return False, fingerprint, age

        # Claim before posting so simultaneous handlers cannot both insert.
        astm_result_cache[fingerprint] = {
            "time": now,
            "client_ip": client_ip,
            "listener_port": listener_port,
            "status": "claimed",
        }

    return True, fingerprint, None


def mark_astm_result_saved(fingerprint):
    with astm_result_cache_lock:
        entry = astm_result_cache.get(fingerprint)
        if entry:
            entry["status"] = "saved"


def release_astm_result_claim(fingerprint):
    """Allow retransmission/alternate network path to retry a failed save."""

    with astm_result_cache_lock:
        astm_result_cache.pop(fingerprint, None)


# ==========================================================
# GENERAL AND RESULT-PARSING HELPERS
# ==========================================================

_NUMBER_RE = re.compile(
    r"^(?:<=|>=|<|>)?\s*"
    r"(?P<number>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)$"
)


def log_error(title, error_text):
    print(f"\n{title}")
    print(error_text)
    if frappe:
        try:
            frappe.log_error(message=error_text, title=title)
        except Exception:
            pass


def get_field(fields, index, default=""):
    try:
        return fields[index]
    except (IndexError, TypeError):
        return default


def split_component(value, index=0):
    if not value:
        return ""
    parts = str(value).split("^")
    return parts[index].strip() if len(parts) > index else ""


def extract_result_value(raw_value, listener_port):
    """Return (QBS value, original R-4 value).

    e411 qualitative R-4 is ``qualitative-code^cutoff-index``. Roche defines
    -1 as negative, 0 as borderline and 1 as positive. QBS requires the numeric
    cutoff index, so only e411 ports use component 2. Unknown formats remain
    untouched. c311/H7600 values are always left as direct R-4 values.
    """

    raw_value = "" if raw_value is None else str(raw_value).strip()

    if listener_port in (4003, 4004):
        components = [part.strip() for part in raw_value.split("^")]
        if len(components) >= 2:
            cutoff_match = _NUMBER_RE.fullmatch(components[1])
            if cutoff_match:
                return cutoff_match.group("number"), raw_value

    direct_match = _NUMBER_RE.fullmatch(raw_value)
    if direct_match:
        return direct_match.group("number"), raw_value

    # Preserve non-numeric, blank and unfamiliar composite results exactly.
    return raw_value, raw_value


def extract_astm_sample_id(fields, listener_port=None):
    """Extract O-2 for the confirmed c311/H7600 and e411 formats."""

    specimen_field = get_field(fields, 2, "").strip()
    if not specimen_field:
        return ""

    components = [part.strip() for part in specimen_field.split("^")]

    # c311/H7600: O-2 = serial^sample_id^...
    if listener_port in (4001, 4002):
        if len(components) > 1 and components[1]:
            return components[1]
        return components[0] if components else ""

    # e411: O-2 begins with the complete sample ID.
    if listener_port in (4003, 4004):
        return components[0] if components else ""

    return components[0] if components else ""


def now_string():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def parse_astm_datetime(value):
    if not value:
        return None
    value = str(value).strip()
    for date_format, length in (
        ("%Y%m%d%H%M%S", 14),
        ("%Y%m%d%H%M", 12),
        ("%Y%m%d", 8),
    ):
        try:
            if len(value) >= length:
                parsed = datetime.strptime(value[:length], date_format)
                return parsed.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return None


# ==========================================================
# ASTM FRAME / CHECKSUM
# ==========================================================

def calculate_astm_checksum(frame_content):
    if isinstance(frame_content, str):
        frame_content = frame_content.encode("ascii", errors="ignore")
    return f"{sum(frame_content) % 256:02X}"


def validate_astm_frame(frame):
    result = {
        "valid": False,
        "frame_number": "",
        "payload": "",
        "is_intermediate": False,
        "received_checksum": "",
        "calculated_checksum": "",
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
    if etb_position >= 0 and (
        terminator_position == -1 or etb_position < terminator_position
    ):
        terminator_position = etb_position
        terminator = ETB
    if terminator_position < 0:
        return result

    checksum_content = frame[1 : terminator_position + 1]
    checksum_start = terminator_position + 1
    checksum_end = checksum_start + 2

    if len(frame) < checksum_end + 2:
        return result
    if frame[checksum_end : checksum_end + 2] != CR + LF:
        print(
            "INVALID ASTM FRAME TERMINATION: "
            f"{frame[checksum_end:checksum_end + 2]!r}"
        )
        return result

    received_checksum = frame[checksum_start:checksum_end].decode(
        "ascii", errors="ignore"
    ).upper()
    calculated_checksum = calculate_astm_checksum(checksum_content)
    frame_text = frame[1:terminator_position].decode(
        "utf-8", errors="ignore"
    )
    frame_number = frame_text[0] if frame_text else ""
    payload = frame_text[1:] if len(frame_text) > 1 else ""

    result.update(
        {
            "valid": received_checksum == calculated_checksum,
            "frame_number": frame_number,
            "payload": payload,
            "is_intermediate": terminator == ETB,
            "received_checksum": received_checksum,
            "calculated_checksum": calculated_checksum,
        }
    )
    return result


def extract_complete_frame(buffer):
    stx_position = buffer.find(STX)
    if stx_position < 0:
        return None, buffer
    buffer = buffer[stx_position:]

    positions = [
        position
        for position in (buffer.find(ETX), buffer.find(ETB))
        if position >= 0
    ]
    if not positions:
        return None, buffer

    terminator_position = min(positions)
    expected_end = terminator_position + 5  # terminator + checksum + CR/LF
    if len(buffer) < expected_end:
        return None, buffer

    return buffer[:expected_end], buffer[expected_end:]


# ==========================================================
# ASTM MESSAGE NORMALIZATION AND PARSING
# ==========================================================

def normalize_astm_message(message):
    if not message:
        return ""
    message = (
        message.replace("\x02", "")
        .replace("\x03", "")
        .replace("\x17", "")
        .replace("\x04", "")
        .replace("\n", "\r")
    )
    records = [record.strip() for record in message.split("\r") if record.strip()]
    return "\r".join(records)


def parse_astm_message(raw_message, listener_port=None, client_ip=None):
    raw_message = normalize_astm_message(raw_message)
    instrument = INSTRUMENT_BY_PORT.get(listener_port, {})
    parsed = {
        "received_at": now_string(),
        "listener_port": listener_port,
        "client_ip": client_ip or "",
        "instrument_name": instrument.get("instrument_name", ""),
        "instrument_code": instrument.get("instrument_code", ""),
        "sender_name": "",
        "sender_version": "",
        "processing_id": "",
        "patient_id": "",
        "patient_name": "",
        "sample_id": "",
        "rack_no": "",
        "position_no": "",
        "order_datetime": None,
        "raw_message": raw_message,
        "results": [],
        "comments": [],
        "has_query": False,
        "termination_code": "",
    }

    current_sample_id = ""
    current_patient_id = ""
    current_patient_name = ""
    records = [record for record in raw_message.split("\r") if record.strip()]
    print(f"[PORT {listener_port}] PARSING {len(records)} ASTM RECORD(S)")

    for record in records:
        print(f"[PORT {listener_port}] RECORD RAW: {record!r}")
        fields = record.split("|")
        record_type = get_field(fields, 0).strip()
        print(f"[PORT {listener_port}] RECORD TYPE: {record_type!r}")

        if record_type == "H":
            parsed["sender_name"] = split_component(get_field(fields, 4), 0)
            parsed["sender_version"] = split_component(get_field(fields, 4), 1)
            parsed["processing_id"] = get_field(fields, 11)

        elif record_type == "P":
            current_patient_id = get_field(fields, 3) or get_field(fields, 2)
            patient_name_field = get_field(fields, 5) or get_field(fields, 4)
            current_patient_name = patient_name_field.replace("^", " ").strip()
            parsed["patient_id"] = current_patient_id
            parsed["patient_name"] = current_patient_name

        elif record_type == "O":
            current_sample_id = extract_astm_sample_id(fields, listener_port)
            parsed["sample_id"] = current_sample_id
            print(
                f"[PORT {listener_port}] SAMPLE ID EXTRACTED: "
                f"{current_sample_id!r}"
            )
            parsed["rack_no"] = get_field(fields, 20)
            parsed["position_no"] = get_field(fields, 21)
            order_datetime_value = get_field(fields, 6) or get_field(fields, 22)
            parsed["order_datetime"] = parse_astm_datetime(order_datetime_value)

        elif record_type == "Q":
            parsed["has_query"] = True
            print(
                f"[PORT {listener_port}] QUERY / TEST-SELECTION RECORD FOUND"
            )

        elif record_type == "R":
            print(f"[PORT {listener_port}] RESULT RECORD FOUND")
            print(f"[PORT {listener_port}] RESULT FIELDS: {fields}")

            test_field = get_field(fields, 2)
            test_code = split_component(test_field, 3)
            if not test_code:
                test_code = split_component(test_field, 0)
            test_name = split_component(test_field, 4) or test_code
            result_datetime = get_field(fields, 12) or get_field(fields, 11)
            raw_result_value = get_field(fields, 3)
            result_value, raw_result_value = extract_result_value(
                raw_result_value, listener_port
            )

            row = {
                "sequence_no": get_field(fields, 1),
                "sample_id": current_sample_id,
                "patient_id": current_patient_id,
                "patient_name": current_patient_name,
                "test_code": test_code,
                "test_name": test_name,
                "result_value": result_value,
                # Used internally for stable deduplication. It is not posted as
                # a separate QBS field; raw_result_record already preserves it.
                "raw_result_value": raw_result_value,
                "result_unit": get_field(fields, 4),
                "reference_range": get_field(fields, 5),
                "abnormal_flag": get_field(fields, 6),
                "result_status": get_field(fields, 8),
                "operator_name": get_field(fields, 10),
                "result_datetime": parse_astm_datetime(result_datetime),
                "instrument_name": parsed.get("instrument_name", ""),
                "raw_result_record": record,
            }
            parsed["results"].append(row)

        elif record_type == "C":
            parsed["comments"].append(
                {
                    "sequence_no": get_field(fields, 1),
                    "comment_source": get_field(fields, 2),
                    "comment": get_field(fields, 3),
                    "raw_comment_record": record,
                }
            )

        elif record_type == "L":
            parsed["termination_code"] = get_field(fields, 2)

    return parsed


# ==========================================================
# QBS / ERPNEXT API
# ==========================================================

def save_single_astm_result(parsed, result):
    # Only fields already present in the supplied QBS DocType are posted.
    payload = {
        "listener_port": str(parsed.get("listener_port") or ""),
        "client_ip": parsed.get("client_ip") or "",
        "received_at": parsed.get("received_at"),
        "instrument_name": (
            result.get("instrument_name")
            or parsed.get("instrument_name")
            or ""
        ),
        "instrument_code": parsed.get("instrument_code") or "",
        "sender_name": parsed.get("sender_name") or "",
        "sender_version": parsed.get("sender_version") or "",
        "patient_id": result.get("patient_id") or parsed.get("patient_id") or "",
        "patient_name": (
            result.get("patient_name") or parsed.get("patient_name") or ""
        ),
        "sample_id": result.get("sample_id") or parsed.get("sample_id") or "",
        "rack_no": parsed.get("rack_no") or "",
        "position_no": parsed.get("position_no") or "",
        "order_datetime": parsed.get("order_datetime"),
        "raw_message": parsed.get("raw_message") or "",
        "processing_status": "New",
        "sequence_no": result.get("sequence_no") or "",
        "test_code": result.get("test_code") or "",
        "test_name": result.get("test_name") or "",
        "result_value": result.get("result_value") or "",
        "result_unit": result.get("result_unit") or "",
        "reference_range": result.get("reference_range") or "",
        "abnormal_flag": result.get("abnormal_flag") or "",
        "result_status": result.get("result_status") or "",
        "operator_name": result.get("operator_name") or "",
        "result_datetime": result.get("result_datetime"),
        "raw_result_record": result.get("raw_result_record") or "",
    }

    print("\n========== ASTM RESULT ==========")
    print("Sample ID:", payload["sample_id"])
    print("Test:", payload["test_code"])
    print("Value:", payload["result_value"], payload["result_unit"])
    print("Instrument:", payload["instrument_name"])
    print("Listener Port:", payload["listener_port"])
    print("==================================")

    response = requests.post(
        f"{QBS_URL}/api/resource/ASTM Listener Result",
        headers=HEADERS,
        json=payload,
        timeout=30,
    )
    print("QBS HTTP STATUS:", response.status_code)
    print("QBS RESPONSE:", response.text)
    response.raise_for_status()
    return response.json()


def save_all_astm_results(parsed):
    results = parsed.get("results", [])
    listener_port = parsed.get("listener_port")
    print(f"\n[PORT {listener_port}] ASTM RESULTS TO PROCESS:", len(results))
    saved_names = []

    for index, result in enumerate(results, start=1):
        claimed, fingerprint, _age = claim_astm_result(parsed, result)
        if not claimed:
            print(
                f"[PORT {listener_port}] [{index}/{len(results)}] "
                "ASTM RESULT ALREADY RECEIVED - NOT SAVED AGAIN"
            )
            continue

        try:
            response = save_single_astm_result(parsed, result)
            docname = response.get("data", {}).get("name")
            mark_astm_result_saved(fingerprint)
            saved_names.append(docname)
            print(
                f"[PORT {listener_port}] [{index}/{len(results)}] "
                f"Saved in QBS: {docname} "
                f"(fingerprint={fingerprint[:16]})"
            )
        except Exception:
            release_astm_result_claim(fingerprint)
            log_error(
                f"ASTM Listener Results Save Error - Port {listener_port}",
                traceback.format_exc(),
            )

    return saved_names


# ==========================================================
# ASTM TCP SERVER
# ==========================================================

class ASTMServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class ASTMTCPHandler(socketserver.BaseRequestHandler):
    def setup(self):
        self.listener_port = self.server.server_address[1]
        self.client_ip = self.client_address[0]
        self.message_parts = []
        self.transmission_started = False
        instrument = INSTRUMENT_BY_PORT.get(self.listener_port, {})
        print("\n==================================")
        print(f"ASTM CONNECTION ON PORT {self.listener_port}")
        print("Instrument:", instrument.get("instrument_name", "Unknown"))
        print("Client:", self.client_address)
        print("==================================")

    def send_ack(self):
        self.request.sendall(ACK)
        print(f"[PORT {self.listener_port}] ACK SENT")

    def send_nak(self):
        self.request.sendall(NAK)
        print(f"[PORT {self.listener_port}] NAK SENT")

    def process_complete_message(self):
        if not self.message_parts:
            print(
                f"[PORT {self.listener_port}] "
                "EOT RECEIVED WITH NO ASTM DATA FRAMES."
            )
            return

        complete_message = normalize_astm_message("".join(self.message_parts))
        self.message_parts = []
        self.transmission_started = False

        print("\n==================================")
        print(f"COMPLETE ASTM MESSAGE ON PORT {self.listener_port}")
        print("==================================")
        print(complete_message.replace("\r", "\n"))

        try:
            parsed = parse_astm_message(
                raw_message=complete_message,
                listener_port=self.listener_port,
                client_ip=self.client_ip,
            )
            print("\nSample ID:", parsed.get("sample_id"))
            print("Patient ID:", parsed.get("patient_id"))
            print("Number of Results:", len(parsed.get("results", [])))

            if not parsed.get("results"):
                if parsed.get("has_query"):
                    print(
                        f"[PORT {self.listener_port}] ASTM QUERY / "
                        "TEST-SELECTION MESSAGE RECEIVED - "
                        "NOT SAVED TO ASTM RESULT"
                    )
                else:
                    print(
                        f"[PORT {self.listener_port}] ASTM MESSAGE CONTAINS "
                        "NO RESULT RECORDS - NOT SAVED TO ASTM RESULT"
                    )
                return

            saved_names = save_all_astm_results(parsed)
            print(
                f"[PORT {self.listener_port}] "
                f"ASTM RESULTS PROCESSED IN QBS: {saved_names}"
            )
        except Exception:
            log_error(
                f"ASTM Message Processing Error - Port {self.listener_port}",
                traceback.format_exc(),
            )

    def process_frame(self, frame):
        validation = validate_astm_frame(frame)
        print(f"[PORT {self.listener_port}] ASTM FRAME")
        print(
            f"[PORT {self.listener_port}] Frame number:",
            validation.get("frame_number"),
        )
        print(
            f"[PORT {self.listener_port}] Received checksum:",
            validation.get("received_checksum"),
        )
        print(
            f"[PORT {self.listener_port}] Calculated checksum:",
            validation.get("calculated_checksum"),
        )
        print(
            f"[PORT {self.listener_port}] Intermediate frame:",
            validation.get("is_intermediate"),
        )

        if not validation.get("valid"):
            print(f"[PORT {self.listener_port}] INVALID ASTM CHECKSUM.")
            self.send_nak()
            return

        self.message_parts.append(validation.get("payload", ""))
        # ACK every valid frame independent of parsing/QBS activity.
        self.send_ack()

    def handle_control_character(self, control_byte):
        if control_byte == ENQ:
            print(f"[PORT {self.listener_port}] ENQ RECEIVED")
            if not self.transmission_started:
                self.message_parts = []
            else:
                print(
                    f"[PORT {self.listener_port}] "
                    "ENQ RECEIVED WHILE ASTM TRANSMISSION ALREADY ACTIVE"
                )
            self.transmission_started = True
            self.send_ack()

        elif control_byte == EOT:
            print(f"[PORT {self.listener_port}] EOT RECEIVED")
            try:
                self.process_complete_message()
            except Exception:
                log_error(
                    f"ASTM Message Processing Error - Port {self.listener_port}",
                    traceback.format_exc(),
                )
                self.message_parts = []
                self.transmission_started = False

        elif control_byte == ACK:
            print(f"[PORT {self.listener_port}] ACK RECEIVED FROM ANALYZER")

        elif control_byte == NAK:
            print(f"[PORT {self.listener_port}] NAK RECEIVED FROM ANALYZER")

    def handle(self):
        buffer = b""
        while True:
            try:
                chunk = self.request.recv(8192)
                if not chunk:
                    print(
                        f"[PORT {self.listener_port}] CLIENT "
                        f"{self.client_address} DISCONNECTED"
                    )
                    break

                print(f"[PORT {self.listener_port}] RX {len(chunk)} byte(s)")
                print(f"[PORT {self.listener_port}] RAW: {chunk!r}")
                print(f"[PORT {self.listener_port}] HEX: {chunk.hex(' ')}")
                buffer += chunk

                while buffer:
                    first_byte = buffer[:1]

                    if first_byte in (ENQ, EOT, ACK, NAK):
                        buffer = buffer[1:]
                        self.handle_control_character(first_byte)
                        continue

                    if first_byte == STX:
                        frame, remaining = extract_complete_frame(buffer)
                        if frame is None:
                            break
                        buffer = remaining
                        self.process_frame(frame)
                        continue

                    if first_byte in (CR, LF, NULL):
                        buffer = buffer[1:]
                        continue

                    print(
                        f"[PORT {self.listener_port}] "
                        f"DISCARDING UNEXPECTED ASTM BYTE: {first_byte!r}"
                    )
                    buffer = buffer[1:]

            except ConnectionResetError:
                print(
                    f"[PORT {self.listener_port}] "
                    f"CONNECTION RESET BY {self.client_address}"
                )
                break
            except Exception:
                log_error(
                    f"ASTM Socket Error - Port {self.listener_port}",
                    traceback.format_exc(),
                )
                break


# ==========================================================
# START MULTIPLE ASTM LISTENERS
# ==========================================================

def run_astm_server(host, port):
    instrument = INSTRUMENT_BY_PORT.get(port, {})
    with ASTMServer((host, port), ASTMTCPHandler) as server:
        print(
            f"ASTM Listener started on {host}:{port} "
            f"[{instrument.get('instrument_name', 'Unknown')}]"
        )
        server.serve_forever()


def start_astm_listeners():
    print("\n==================================")
    print("STARTING QBS ASTM LISTENERS V4")
    print("==================================")

    if not QBS_URL:
        raise RuntimeError("QBS_URL is not configured.")
    if not QBS_API_KEY or not QBS_API_SECRET:
        raise RuntimeError("QBS API credentials are not configured.")

    server_threads = []
    for port in ASTM_LISTENER_PORTS:
        thread = threading.Thread(
            target=run_astm_server,
            args=(ASTM_LISTENER_HOST, port),
            name=f"ASTM-Listener-{port}",
            daemon=False,
        )
        thread.start()
        server_threads.append(thread)

    print("\nASTM listeners active:", ASTM_LISTENER_PORTS)
    print("Result duplicate TTL:", ASTM_RESULT_DEDUP_TTL_SECONDS, "seconds")

    for thread in server_threads:
        thread.join()


if __name__ == "__main__":
    start_astm_listeners()
