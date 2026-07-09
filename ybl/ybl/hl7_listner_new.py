import frappe
from datetime import datetime

import os
import socket
import socketserver
import requests
from dotenv import load_dotenv

load_dotenv()

QBS_URL = os.getenv("QBS_URL")
QBS_API_KEY = os.getenv("QBS_API_KEY")
QBS_API_SECRET = os.getenv("QBS_API_SECRET")

LISTENER_HOST = os.getenv("LISTENER_HOST", "0.0.0.0")
LISTENER_PORT = int(os.getenv("LISTENER_PORT", "56000"))

HEADERS = {
    "Authorization": f"token {QBS_API_KEY}:{QBS_API_SECRET}",
    "Content-Type": "application/json"
}

def get_field(fields, index, default=""):
    """Safely get HL7 field by index."""
    try:
        return fields[index]
    except Exception:
        return default


def parse_roche_datetime(value):
    """Convert Roche HL7 datetime YYYYMMDDHHMMSS to ERPNext datetime."""
    if not value:
        return None

    value = value.split("+")[0].strip()

    try:
        if len(value) >= 14:
            return datetime.strptime(value[:14], "%Y%m%d%H%M%S")
        elif len(value) == 8:
            return datetime.strptime(value, "%Y%m%d")
    except Exception:
        return None

    return None


def split_component(value, index=0):
    """Split HL7 component using ^."""
    if not value:
        return ""
    parts = value.split("^")
    return parts[index] if len(parts) > index else ""


def parse_instrument(value):
    """
    OBX-18 example:
    e801^ROCHE~42A7-06^ROCHE~1^ROCHE
    """
    result = {
        "instrument_name": "",
        "instrument_serial": "",
        "module_no": "",
    }

    if not value:
        return result

    parts = value.split("~")

    if len(parts) > 0:
        result["instrument_name"] = split_component(parts[0], 0)

    if len(parts) > 1:
        result["instrument_serial"] = split_component(parts[1], 0)

    if len(parts) > 2:
        result["module_no"] = split_component(parts[2], 0)

    return result


def clean_hl7_message(raw_message):
    """
    Remove MLLP framing and normalize HL7 line endings.
    """

    if not raw_message:
        return ""

    msg = (
        raw_message
        .replace("\x0b", "")
        .replace("\x1c", "")
        .replace("\x0d", "\r")
    )

    msg = msg.replace("\\r", "\r")
    msg = msg.replace("\n", "\r")

    segments = [
        s.strip()
        for s in msg.split("\r")
        if s.strip()
    ]

    return "\r".join(segments)

def get_msh_field(message, field_number):

    for segment in message.split("\r"):

        if segment.startswith("MSH|"):

            fields = segment.split("|")

            if len(fields) > field_number:
                return fields[field_number]

    return None


def create_hl7_ack(message_control_id):

    timestamp = datetime.now().strftime(
        "%Y%m%d%H%M%S"
    )

    ack = (
        f"MSH|^~\\&|ERPNext|LAB|ROCHE|LAB|{timestamp}||ACK|{message_control_id}|P|2.5.1\r"
        f"MSA|AA|{message_control_id}\r"
    )

    return f"\x0b{ack}\x1c\x0d"


def parse_roche_oul_r22(raw_message):
    """
    Parses Roche OUL^R22 result message.
    Returns structured dict.
    """

    raw_message = clean_hl7_message(raw_message)
    segments = [s for s in raw_message.split("\r") if s.strip()]

    data = {
        "message_control_id": "",
        "message_type": "",
        "sample_barcode": "",
        "rack_no": "",
        "position_no": "",
        "test_code": "",
        "test_name": "",
        "result_value": "",
        "result_unit": "",
        "result_flag": "",
        "result_status": "",
        "instrument_name": "",
        "instrument_serial": "",
        "module_no": "",
        "observation_datetime": None,
        "raw_message": raw_message,
        "results": [],
    }

    seen_obx = set()

    for segment in segments:
        fields = segment.split("|")
        seg_type = fields[0]

        if seg_type == "MSH":
            data["message_type"] = get_field(fields, 8)
            data["message_control_id"] = get_field(fields, 9)

        elif seg_type == "SPM":
            # SPM-2 = Sample ID
            sample = get_field(fields, 2)
            data["sample_barcode"] = sample.split("&")[0] if sample else ""

        elif seg_type == "SAC":
            # SAC-3 = container/sample barcode
            sac_sample = get_field(fields, 3)
            if sac_sample and not data["sample_barcode"]:
                data["sample_barcode"] = split_component(sac_sample, 0)

            data["rack_no"] = get_field(fields, 10)
            data["position_no"] = get_field(fields, 11)

        elif seg_type == "OBR":
            obr_test = get_field(fields, 4)
            data["test_code"] = split_component(obr_test, 0)
            data["test_name"] = split_component(obr_test, 1)

        elif seg_type == "OBX":
            obx_no = get_field(fields, 1)
            value_type = get_field(fields, 2)
            obs_id = get_field(fields, 3)
            obs_value = get_field(fields, 5)
            unit = get_field(fields, 6)
            abnormal_flag = get_field(fields, 8)
            result_status = get_field(fields, 11)
            instrument_field = get_field(fields, 18)
            obs_datetime = get_field(fields, 19)

            # avoid duplicate OBX rows
            unique_key = f"{obx_no}|{value_type}|{obs_id}|{obs_value}"
            if unique_key in seen_obx:
                continue
            seen_obx.add(unique_key)

            instrument = parse_instrument(instrument_field)

            row = {
                "obx_no": int(obx_no) if str(obx_no).isdigit() else 0,
                "value_type": value_type,
                "observation_code": split_component(obs_id, 0),
                "observation_name": split_component(obs_id, 1),
                "observation_value": obs_value,
                "unit": split_component(unit, 0),
                "abnormal_flag": split_component(abnormal_flag, 0),
                "result_status": result_status,
                "instrument": instrument.get("instrument_name"),
                "instrument_serial": instrument.get("instrument_serial"),
                "module_no": instrument.get("module_no"),
                "observation_datetime": parse_roche_datetime(obs_datetime),
                "raw_obx": segment,
            }

            data["results"].append(row)

            # Main result is usually OBX with value type NM
            if value_type == "NM" and not data["result_value"]:
                data["test_code"] = row["observation_code"]
                data["test_name"] = row["observation_name"] or row["observation_code"]
                data["result_value"] = row["observation_value"]
                data["result_unit"] = row["unit"]
                data["result_flag"] = row["abnormal_flag"]
                data["result_status"] = row["result_status"]
                data["instrument_name"] = row["instrument"]
                data["instrument_serial"] = row["instrument_serial"]
                data["module_no"] = row["module_no"]
                data["observation_datetime"] = row["observation_datetime"]

    return data


def save_roche_result(raw_message):

    parsed = parse_roche_oul_r22(raw_message)

    payload = {
        "message_control_id": parsed.get("message_control_id"),
        "message_type": parsed.get("message_type"),
        "sample_barcode": parsed.get("sample_barcode"),
        "rack_no": parsed.get("rack_no"),
        "position_no": parsed.get("position_no"),
        "test_code": parsed.get("test_code"),
        "test_name": parsed.get("test_name"),
        "result_value": parsed.get("result_value"),
        "result_unit": parsed.get("result_unit"),
        "result_flag": parsed.get("result_flag"),
        "result_status": parsed.get("result_status"),
        "instrument_name": parsed.get("instrument_name"),
        "instrument_serial": parsed.get("instrument_serial"),
        "module_no": parsed.get("module_no"),
        "raw_message": parsed.get("raw_message"),
        "processing_status": "New",
        "results": []
    }

    if parsed.get("observation_datetime"):
        payload["observation_datetime"] = (
            parsed["observation_datetime"]
            .strftime("%Y-%m-%d %H:%M:%S")
        )

    for row in parsed.get("results", []):

        child_row = row.copy()

        if child_row.get("observation_datetime"):
            child_row["observation_datetime"] = (
                child_row["observation_datetime"]
                .strftime("%Y-%m-%d %H:%M:%S")
            )

        payload["results"].append(child_row)

    response = requests.post(
        f"{QBS_URL}/api/resource/HL7 Result",
        headers=HEADERS,
        json=payload,
        timeout=30
    )

    print("\nERPNext Response:")
    print(response.status_code)
    print(response.text)

    response.raise_for_status()

    return response.json()

class HL7Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


class HL7TCPHandler(socketserver.BaseRequestHandler):

    START_BLOCK = b"\x0b"
    END_BLOCK = b"\x1c\x0d"

    def handle(self):

        print(
            f"Connection from "
            f"{self.client_address}"
        )

        buffer = b""

        while True:

            try:

                chunk = self.request.recv(8192)

                if not chunk:
                    print(
                        "Client disconnected"
                    )
                    break

                buffer += chunk

                while self.END_BLOCK in buffer:

                    start = buffer.find(
                        self.START_BLOCK
                    )

                    end = buffer.find(
                        self.END_BLOCK
                    )

                    if start == -1:
                        buffer = b""
                        break

                    raw_message_bytes = buffer[
                        start:end
                    ]

                    buffer = buffer[
                        end + len(self.END_BLOCK):
                    ]

                    raw_message = (
                        raw_message_bytes.decode(
                            "utf-8",
                            errors="ignore"
                        )
                    )

                    cleaned_message = (
                        clean_hl7_message(
                            raw_message
                        )
                    )

                    print(
                        "\n=========================="
                    )
                    print(
                        "HL7 MESSAGE RECEIVED"
                    )
                    print(
                        "=========================="
                    )

                    print(cleaned_message)

                    try:

                        parsed = (
                            parse_roche_oul_r22(
                                cleaned_message
                            )
                        )

                        print(
                            "\nSample Barcode:",
                            parsed.get(
                                "sample_barcode"
                            )
                        )

                        print(
                            "Test:",
                            parsed.get(
                                "test_code"
                            )
                        )

                        print(
                            "Value:",
                            parsed.get(
                                "result_value"
                            )
                        )

                        docname = (
                            save_roche_result(
                                cleaned_message
                            )
                        )

                        print(
                            f"Saved: {docname}"
                        )

                        message_control_id = (
                            get_msh_field(
                                cleaned_message,
                                9
                            )
                        )

                        ack = create_hl7_ack(
                            message_control_id
                        )

                        self.request.sendall(
                            ack.encode(
                                "utf-8"
                            )
                        )

                        print(
                            f"ACK SENT : {message_control_id}"
                        )

                    except Exception as e:

                        print("\nERROR PROCESSING MESSAGE")
                        print(str(e))

                        import traceback
                        print(traceback.format_exc())

            except Exception:

                frappe.log_error(
                    frappe.get_traceback(),
                    "HL7 Socket Error"
                )

                print(
                    frappe.get_traceback()
                )

                break


def start_listener():

    print("Starting HL7 Listener...")

    server = HL7Server(
        (LISTENER_HOST, LISTENER_PORT),
        HL7TCPHandler
    )

    print(
        f"HL7 Listener Started on "
        f"{LISTENER_HOST}:{LISTENER_PORT}"
    )

    server.serve_forever()

if __name__ == "__main__":
    print("Starting HL7 Listener...")
    start_listener()