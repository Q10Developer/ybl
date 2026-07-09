import frappe
import json


@frappe.whitelist()
def test_astm_message():

    astm_message = """
H|\\^&|||MINDRAY_BC6800|||||LIS||P|E1394-97
P|1
O|1|240625001||^^^WBC\\^^^RBC\\^^^HGB\\^^^PLT|R
R|1|^^^WBC|7.80|10^3/uL|4.0-11.0|N||F
R|2|^^^RBC|4.85|10^6/uL|4.2-5.8|N||F
R|3|^^^HGB|13.50|g/dL|12.0-17.0|N||F
R|4|^^^PLT|250|10^3/uL|150-450|N||F
L|1|N
"""

    sample_id = ""
    patient_id = "P001"
    patient_name = "ASTM TEST"

    results = []

    for line in astm_message.strip().split("\n"):

        fields = line.strip().split("|")

        if fields[0] == "O":

            sample_id = fields[2]

        elif fields[0] == "R":

            test_code = fields[2].split("^")[-1]

            results.append({
                "test_code": test_code,
                "result_value": fields[3],
                "uom": fields[4],
                "reference_range": fields[5],
                "abnormal_flag": fields[6]
            })

    log_doc = frappe.get_doc({
        "doctype": "Instrument Message Log",
        "received_at": frappe.utils.now(),
        "message_type": "ASTM",
        "patient_id": patient_id,
        "patient_name": patient_name,
        "sample_id": sample_id,
        "order_id": sample_id,
        "raw_message": astm_message,
        "parsed_json": json.dumps(results, indent=4),
        "status": "Parsed"
    })

    log_doc.insert(ignore_permissions=True)

    for result in results:

        frappe.get_doc({
            "doctype": "Instrument Result Queue",
            "sample_id": sample_id,
            "order_id": sample_id,
            "patient_id": patient_id,
            "patient_name": patient_name,
            "analyzer_test_code": result["test_code"],
            "test_name": result["test_code"],
            "result_value": result["result_value"],
            "uom": result["uom"],
            "reference_range": result["reference_range"],
            "abnormal_flag": result["abnormal_flag"],
            "status": "Pending Validation"
        }).insert(ignore_permissions=True)

    frappe.db.commit()

    return {
        "status": "success",
        "records_created": len(results)
    }