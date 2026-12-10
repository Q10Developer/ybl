import os
import re
from datetime import datetime

import frappe
import fitz
import pytesseract
from PIL import Image
from pytesseract import Output


MONTH_YEAR = r"([A-Za-z]{3,9}[ ,.\-/]*\d{4}|\d{1,2}\s*[/\-]\s*\d{4})"


def _check_file_access(file_url):
    file_name = frappe.db.get_value("File", {"file_url": file_url}, "name")

    if not file_name:
        frappe.throw(f"File not found: {file_url}")

    if not frappe.get_doc("File", file_name).is_downloadable():
        frappe.throw("You do not have permission to read this file.")


def _resolve_path(file_url):
    relative_path = file_url.lstrip("/")

    if relative_path.startswith("private/files/"):
        return frappe.get_site_path(relative_path)

    return frappe.get_site_path("public", relative_path)


def _load_image(path):
    ext = os.path.splitext(path)[1].lower()

    if ext == ".pdf":
        pdf = fitz.open(path)

        try:
            pix = pdf[0].get_pixmap(dpi=300, alpha=False)
            return Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        finally:
            pdf.close()

    if ext in (".jpg", ".jpeg", ".png"):
        return Image.open(path).convert("RGB")

    frappe.throw("Unsupported file type. Only PDF, JPG, JPEG and PNG are supported.")


def _search(pattern, text, flags=re.I):
    match = re.search(pattern, text, flags)
    return match.group(1).strip(" \t:-") if match else ""


def _iso_date(value):
    value = re.sub(r"\s", "", value or "").replace(".", "/").replace("-", "/")

    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(value, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue

    return ""


def _parse_header(text):
    description = _search(
        r"Description\s+of\s+Product\s*[:\-]?\s*(.+?)(?=\n[ \t]*Batch\s*No)",
        text, re.I | re.S
    )

    if description:
        description = "\n".join(
            re.sub(r"\s+", " ", line).strip()
            for line in description.splitlines() if line.strip()
        )

    values = {
        "certificate_no": (
            _search(r"Certificate\s*No\.?\s*[:\-]?\s*([A-Z]{1,4}\s?\d{3,})", text)
            or _search(r"id=\d*([A-Z]{1,4}\d{3,})", text)
        ),
        "date_of_certifiate": _iso_date(_search(
            r"Date\s+of\s+Certificate\s*[:\-]?\s*(\d{1,2}\s*[/\-.]\s*\d{1,2}\s*[/\-.]\s*\d{2,4})",
            text
        )),
        "batch_no": _search(r"Batch\s*No\.?\s*[:\-]?\s*([A-Za-z0-9\-/]+)", text),
        "cat_no": _search(r"Cat\s*No\.?\s*[:\-]?\s*([A-Za-z0-9\-/]+)", text),
        "grade": _search(r"Grade\s*[:\-]?[ \t]*([A-Za-z]+(?:[ \t][A-Za-z]+)?)", text),
        "origin": _search(
            r"Origin\s*[:\-]?[ \t]*([A-Za-z ]+?)(?=[ \t]{2,}|\n|Manufacturing|$)", text
        ),
        "manufacturing": _search(r"Manufacturing\s*[:\-]?\s*" + MONTH_YEAR, text),
        "expiry": _search(r"Expiry\s*[:\-]?\s*" + MONTH_YEAR, text),
        "description_of_product": description,
    }

    return {k: v for k, v in values.items() if v}


def _parse_tests(image):
    d = pytesseract.image_to_data(image, config="--psm 6", output_type=Output.DICT)

    words = [
        {"x": d["left"][i], "y": d["top"][i], "w": d["width"][i], "t": d["text"][i].strip()}
        for i in range(len(d["text"]))
        if d["text"][i].strip() and float(d["conf"][i]) > 0
    ]

    def find(label):
        return next((w for w in words if w["t"].lower().startswith(label)), None)

    method, accept, obs = find("method"), find("acceptance"), find("observation")

    if not (method and accept and obs):
        return []

    header_y = obs["y"]

    test_x = min(
        (w["x"] for w in words
         if w["t"].lower() == "test" and abs(w["y"] - header_y) < 25),
        default=method["x"] - 140
    )

    opinion = find("opinion")
    end_y = opinion["y"] if opinion else 10 ** 9

    serials = sorted(
        [w for w in words
         if re.fullmatch(r"\d{2}", w["t"])
         and w["x"] < test_x - 15
         and header_y + 20 < w["y"] < end_y],
        key=lambda w: w["y"]
    )

    columns = [
        ("test", test_x - 15),
        ("test_method", method["x"] - 15),
        ("acceptance_criteria", accept["x"] - 15),
        ("observation", obs["x"] - 15),
    ]

    max_x = obs["x"] + obs["w"]
    rows = []

    for i, serial in enumerate(serials):
        top = serial["y"] - 12
        bottom = serials[i + 1]["y"] - 12 if i + 1 < len(serials) else end_y

        cells = {name: [] for name, _ in columns}

        row_words = sorted(
            (w for w in words
             if top <= w["y"] < bottom and test_x - 15 <= w["x"] < max_x),
            key=lambda w: (round(w["y"] / 15), w["x"])
        )

        for w in row_words:
            column = [name for name, x in columns if w["x"] >= x][-1]
            cells[column].append(w["t"])

        row = {name: " ".join(parts) for name, parts in cells.items()}

        if row["test"]:
            rows.append(row)

    return rows


@frappe.whitelist()
def parse_coa_file(file_url):
    """
    Called from the form as soon as a file is attached, BEFORE saving.
    Returns the parsed values; the client script puts them on the form.
    """
    if not file_url:
        frappe.throw("Please attach a file.")

    if not (
        frappe.has_permission("COA", "create")
        or frappe.has_permission("COA", "write")
    ):
        frappe.throw("Not permitted", frappe.PermissionError)

    _check_file_access(file_url)

    path = _resolve_path(file_url)

    if not os.path.exists(path):
        frappe.throw(f"File not found: {path}")

    image = _load_image(path)

    values = _parse_header(pytesseract.image_to_string(image, config="--psm 6"))

    tests = _parse_tests(image)

    if tests:
        values["test"] = tests

    return values