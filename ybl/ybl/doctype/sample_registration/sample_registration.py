# Copyright (c) 2026, Astha and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
import re
from frappe.model.naming import make_autoname
import operator
from frappe.utils import nowdate, nowtime
import openpyxl
from openpyxl.styles import Font, Alignment
from frappe.utils.file_manager import save_file
from frappe import _

# ==========================================================
# SAMPLE ID FORMAT CONFIGURATION
# ==========================================================

SAMPLE_ID_FORMATS = {
    "YYC": {
        "pattern": r"^\d{2}C\d{6}$",
        "sample_description": "Cancer Fluid"
    },

    # Add new formats here when identified.
    #
    # "ABC": {
    #     "pattern": r"^ABC\d{4}$",
    #     "sample_description": "Other Fluid"
    # },
    #
    # "LAB": {
    #     "pattern": r"^LAB-\d{4}-\d{3}$",
    #     "sample_description": "Another Description"
    # },
}


# ==========================================================
# IDENTIFY SAMPLE DESCRIPTION FROM SAMPLE ID
# ==========================================================

def get_sample_description_for_id(sample_id):

    for format_name, config in SAMPLE_ID_FORMATS.items():

        if re.fullmatch(config["pattern"], sample_id, flags=re.IGNORECASE):
            return config["sample_description"]

    return None


# ==========================================================
# NATURAL SAMPLE ID COMPARISON
# ==========================================================

def get_sample_id_parts(sample_id):
    """
    Splits an ID into numeric and non-numeric portions.

    Example:
        26C000123 -> ['26', 'C', '000123']
        ABC-001  -> ['ABC-', '001']
    """

    return re.findall(r"\d+|\D+", str(sample_id).strip())


def sample_id_in_range(sample_id, start_sample_id, end_sample_id):
    """
    Checks whether sample_id falls within the given range.

    Numeric portions are compared as integers.
    Non-numeric portions must have the same structure.

    This avoids incorrect comparisons caused by different
    numeric lengths such as 9 and 100.
    """

    sample_parts = get_sample_id_parts(sample_id)
    start_parts = get_sample_id_parts(start_sample_id)
    end_parts = get_sample_id_parts(end_sample_id)

    # All three IDs must have the same token structure.
    if not (
        len(sample_parts) == len(start_parts) == len(end_parts)
    ):
        return False

    sample_numbers = []
    start_numbers = []
    end_numbers = []

    for sample_part, start_part, end_part in zip(
        sample_parts,
        start_parts,
        end_parts
    ):

        sample_is_number = sample_part.isdigit()
        start_is_number = start_part.isdigit()
        end_is_number = end_part.isdigit()

        # All corresponding portions must be numeric or text.
        if not (
            sample_is_number == start_is_number == end_is_number
        ):
            return False

        if sample_is_number:

            sample_numbers.append(int(sample_part))
            start_numbers.append(int(start_part))
            end_numbers.append(int(end_part))

        else:

            # Prefixes and separators must match.
            if not (
                sample_part.casefold()
                == start_part.casefold()
                == end_part.casefold()
            ):
                return False

    if not sample_numbers:
        return False

    return start_numbers <= sample_numbers <= end_numbers


# ==========================================================
# FETCH ALL PERMISSION-ALLOWED MULTIPLE ENTRY RECORDS
# ==========================================================

def get_multiple_entry_records(filters):

    records = []
    page_size = 5000
    start = 0

    while True:

        batch = frappe.get_list(
            "Sample Registration",
            filters=filters,
            fields=[
                "name",
                "start_sample_id",
                "end_sample_id"
            ],
            limit_start=start,
            limit_page_length=page_size
        )

        records.extend(batch)

        if len(batch) < page_size:
            break

        start += page_size

    return records


# ==========================================================
# SEARCH SAMPLE REGISTRATION BY SAMPLE ID
# ==========================================================

@frappe.whitelist()
def search_by_sample_id(sample_id):

    if not sample_id:
        frappe.throw(_("Please enter a Sample ID."))

    sample_id = str(sample_id).strip()

    if not sample_id:
        frappe.throw(_("Please enter a valid Sample ID."))

    # Get all configured Sample Descriptions.
    configured_descriptions = list({
        config["sample_description"]
        for config in SAMPLE_ID_FORMATS.values()
    })

    # Identify the Sample Description for the entered ID.
    matched_description = get_sample_description_for_id(sample_id)

    # ------------------------------------------------------
    # DESCRIPTION FILTER
    # ------------------------------------------------------

    description_filters = []

    if matched_description:

        # Known format: search only its mapped description.
        description_filters.append([
            "sample_description",
            "=",
            matched_description
        ])

    elif configured_descriptions:

        # Unknown format: exclude all configured descriptions.
        description_filters.append([
            "sample_description",
            "not in",
            configured_descriptions
        ])

    # ------------------------------------------------------
    # CASE 1: SINGLE ENTRY
    # ------------------------------------------------------

    single_filters = [
        ["registration_type", "=", "Single Entry"],
        ["sample_id", "=", sample_id]
    ] + description_filters

    single_records = frappe.get_list(
        "Sample Registration",
        filters=single_filters,
        fields=["name"],
        limit_page_length=0
    )

    # ------------------------------------------------------
    # CASE 2: MULTIPLE ENTRY
    # ------------------------------------------------------

    multiple_filters = [
        ["registration_type", "=", "Multiple Entry"]
    ] + description_filters

    multiple_records = get_multiple_entry_records(
        multiple_filters
    )

    matching_multiple_records = []

    for record in multiple_records:

        if not record.start_sample_id or not record.end_sample_id:
            continue

        if sample_id_in_range(
            sample_id,
            record.start_sample_id,
            record.end_sample_id
        ):
            matching_multiple_records.append(record.name)

    # ------------------------------------------------------
    # COMBINE BOTH RESULTS
    # ------------------------------------------------------

    matching_records = list(dict.fromkeys(
        [record.name for record in single_records]
        + matching_multiple_records
    ))

    return matching_records





# Map condition strings to safe Python operators
ops = {
    "<=": operator.le,
    ">=": operator.ge,
    "<": operator.lt,
    ">": operator.gt,
    "==": operator.eq,
}

test_table_map = {
    "CA15-3 2": "ca_15_3_result",
    "CA19-9": "ca_19_9_test_result",
    "CA72-4": "ca_72_4_and_id_result",
    "HBSAGII": "ca_72_4_and_id_result",
    "AHIV": "hiv_result",
    "A HCV2": "hcv_result",
}

id_individual_tests = {
    "HBSAGII Pool": "HBSAGII",
    "AHIV Pool": "AHIV",
    "A HCV2 Pool": "A HCV2",
    "CA72-4 Pool": "CA72-4",
    "CEA Pool": "CEA",
    "CA125 Pool": "CA125",
}


#------------------------------------------------------------------#
#-----DILUTION TABLE LOGIC AND UPDATED TEST RESULT ENTRY LOGIC-----#
#------------------------------------------------------------------#
READY_TO_TEST_FIELD = "ready_to_test"              # checkbox on Sample Registration
DILUTION_TABLE_FIELD = "test_dilution"             # child table on Sample Registration
DILUTION_TABLE_TEST_FIELD = "test_name"            # column: which test (Test Master name)
DILUTION_TABLE_FACTOR_FIELD = "dilution_factor"    # column: e.g. 10, 100
 
 
#READ THE DILUTION ENTERED BY THE USER FOR A TEST. Returns e.g. "10 DIL".
#IF THE USER DID NOT ENTER ONE (or it is not a whole number), THE EXISTING HARDCODED DEFAULT IS USED,
#SO NOTHING BREAKS FOR REGISTRATIONS THAT DON'T FILL THE TABLE.
def get_test_dilution(doc, test_name, default):
    for row in (doc.get(DILUTION_TABLE_FIELD) or []):
        if row.get(DILUTION_TABLE_TEST_FIELD) != test_name:
            continue
 
        raw = row.get(DILUTION_TABLE_FACTOR_FIELD)
 
        # accepts a plain number (10, "10", 10.0) or text like "10 DIL"
        try:
            number = float(raw)
        except (TypeError, ValueError):
            digits = re.sub(r"\D", "", str(raw or ""))
            number = int(digits) if digits else 0
 
        if number > 0 and number == int(number):
            return f"{int(number)} DIL"
 
    return default   


def _sample_key(sample_id):
    match = re.match(r"^(.*?)(\d+)$", str(sample_id).strip())
    if not match:
        return (str(sample_id).strip(), None)
    return (match.group(1), int(match.group(2)))
 
 
def get_invalid_sample_keys(doc):
    return {
        _sample_key(row.sample_id)
        for row in (doc.get("invalid_sample_table") or [])
        if row.sample_id and str(row.sample_id).strip()
    }


def sample_id_sort_key(sample_id):
    """Sort sample IDs naturally by prefix and numeric suffix."""
    value = str(sample_id or "").strip()

    match = re.match(r"^(.*?)(\d+)$", value)

    if match:
        return (
            match.group(1),
            0,
            int(match.group(2)),
            value
        )

    return (value, 1, 0, value)

def sort_result_child_tables(doc):
    """Sort all required result child tables by Sample ID."""

    sample_id_tables = [
        "hcv_result",
        "hiv_result",
        "ca_72_4_and_id_result",
        "ca_19_9_test_result",
        "sample_id_list",
        "pool_sample_result",
        "ca_15_3_result",
    ]

    for table_field in sample_id_tables:

        rows = list(doc.get(table_field) or [])

        def get_row_sample_id(row):

            sample_id = row.get("sample_id")

            if not sample_id and row.get("test_result_entry"):
                sample_id = frappe.db.get_value(
                    "Test Result Entry",
                    row.test_result_entry,
                    "sample_id"
                )

            return sample_id

        rows.sort(
            key=lambda row: sample_id_sort_key(
                get_row_sample_id(row)
            )
        )

        for i, row in enumerate(rows, 1):
            row.idx = i
        doc.set(table_field, rows)

    # Pool Result contains sample ranges,
    # so sort it using start_sample_id.
    pool_rows = list(doc.get("pool_result") or [])

    pool_rows.sort(
        key=lambda row: sample_id_sort_key(
            row.get("start_sample_id")
        )
    )

    for i, row in enumerate(pool_rows, 1):
        row.idx = i
    doc.set("pool_result", pool_rows)

def to_float(value):
    """Number inside a value that may carry text, e.g. '100 U/ML' -> 100.0"""
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value or "").replace(",", ""))
    if not match:
        raise ValueError(f"No number found in {value!r}")
    return float(match.group())

def safe_save(doc, **kwargs):
    """Save doc, retrying once with a reload if another process modified it in the meantime."""
    for attempt in range(3):
        try:
            doc.save(**kwargs)
            return doc
        except frappe.TimestampMismatchError:
            if (
                doc.doctype == "Sample Registration"
                and doc.get("custom_screening_state")
            ):
                raise
            doc.reload()
    doc.save(**kwargs)
    return doc

#INDIVIDUAL SAMPLE ID TESTS
@frappe.whitelist()
def fetch_and_append_results(name, test):
    frappe.db.sql("SELECT name FROM `tabSample Registration` WHERE name=%s FOR UPDATE", (name,))
    doc = frappe.get_doc("Sample Registration", name)

    if doc.get("custom_screening_state") and getattr(frappe.local, "request", None):
        return [False, "Screening is managed automatically by the server."]


    # Field selection varies for CA 19-9
    fields = ["name", "sample_id", "test_name", "actual_value", "docstatus", "dilution", "pool_no"]
    if test == "CA19-9":
        fields.append("cross_percent")

    records = frappe.get_all(
        "Test Result Entry",
        filters={"sample_registartion": doc.name, "test_name": test, "docstatus": ["!=", 2]},
        fields=fields
    )

    records = [r for r in records if r.sample_id and not r.dilution and not r.pool_no]

    if not records:
        return [False, "No records found."]

    # cutoff_value, condition = frappe.db.get_value(
    #     "Test Master", {"name": test}, ["cutoff", "condition"]
    # )
    # if not cutoff_value or not condition:
    #     return [False, "Cutoff or condition not defined in Test Master"]

    if test == "CA19-9":
        cutoff_value, condition = frappe.db.get_value(
            "Test Master",
            {"name": test},
            ["cross_contamination_cutoff", "cross_contamination_condition"]
        )
    else:
        cutoff_value, condition = frappe.db.get_value(
            "Test Master",
            {"name": test},
            ["cutoff", "condition"]
        )

    # Completeness check
    if test == "CA19-9":
        incomplete = [r for r in records if (r.cross_percent is None or str(r.cross_percent).strip() == "") or r.docstatus != 1]
    else:
        incomplete = [r for r in records if (r.actual_value is None or str(r.actual_value).strip() == "") or r.docstatus != 1]

    if incomplete:
        return [False, "This test is currently in process and results are not yet submitted."]

    test_table = test_table_map.get(test)
    if not test_table:
        return [False, f"No child table mapping defined for {test}"]

    # Append logic
    hbsag_appended = False
    hiv_positive_sample_ids = set()
    ca19_9_appended_sample_ids = set()
    hbsag_appended_sample_ids = set()
    table_was_empty = not getattr(doc, test_table)
    hbsag_out_of_cutoff_sample_ids = set()

    for r in records:
        if test in ["CA72-4", "HBSAGII"]:
            # ✅ only take entries from this stage, not the earlier pool-stage ones (dilution="10 DIL")
            if r.dilution:
                continue
            
            # ✅ no cutoff check for these two — just append if not already present
            already_exists = any(row.test_result_entry == r.name for row in getattr(doc, test_table))
            if already_exists:
                continue
            child = doc.append(test_table, {})
            child.test_result_entry = r.name
            if test == "HBSAGII":
                hbsag_appended = True
                if r.sample_id:
                    hbsag_appended_sample_ids.add(r.sample_id)
                    # ✅ only mark for HIV creation if actual_value is genuinely out of cutoff
                    if ops[condition](float(r.actual_value), to_float(cutoff_value)):
                        hbsag_out_of_cutoff_sample_ids.add(r.sample_id)
        else:
            # cutoff check still applies here — CA 19-9, HIV, HCV
            value = float(r.cross_percent) if test == "CA19-9" else float(r.actual_value)
            if ops[condition](value, to_float(cutoff_value)):
                if table_was_empty:
                    already_exists = any(row.test_result_entry == r.name for row in getattr(doc, test_table))
                    if already_exists:
                        continue
                    child = doc.append(test_table, {})
                    child.test_result_entry = r.name
                    if test == "CA19-9":
                        ca19_9_appended_sample_ids.add(r.sample_id)
                    if test == "AHIV":
                        hiv_positive_sample_ids.add(r.sample_id)
                    elif test == "HCV Roche":
                        make_next_test_entry(doc, test)

    if test == "AHIV" and hiv_positive_sample_ids:
        hcv_created = make_next_test_entry(
            doc, "AHIV",
            sample_ids=hiv_positive_sample_ids
        )
        doc.hcv_count = (doc.hcv_count or 0) + hcv_created

    # Next test entry logic
    if test == "CA19-9":
        ca_72_4_created, hbsag_created = make_next_test_entry(doc, test, sample_ids=ca19_9_appended_sample_ids)
        doc.ca_72_4_and_id_count = (doc.ca_72_4_and_id_count or 0) + ca_72_4_created
        doc.hbsag_count = (doc.hbsag_count or 0) + hbsag_created

    if test == "HBSAGII" and hbsag_appended:
        # hiv_created = make_next_test_entry(doc, "HBSAGII", sample_ids=hbsag_appended_sample_ids)
        hiv_created = make_next_test_entry(doc, "HBSAGII", sample_ids=hbsag_out_of_cutoff_sample_ids)   # ✅ not hbsag_appended_sample_ids
        doc.hiv_count = (doc.hiv_count or 0) + hiv_created

    # Sort all result child tables
    sort_result_child_tables(doc)

    if doc.get("custom_screening_state"):
        safe_save(doc, ignore_permissions=True)
    else:
        safe_save(doc)

    return [True, "Results appended successfully.", {
        "cutoff": cutoff_value,
        "condition": condition,
        "type": "individual"
    }]

# #INDIVIDUAL SAMPLE ID TESTS
# @frappe.whitelist()
# def fetch_and_append_results(name, test):
#     frappe.db.sql("SELECT name FROM `tabSample Registration` WHERE name=%s FOR UPDATE", (name,))   # ✅ add this line
#     doc = frappe.get_doc("Sample Registration", name)

#     # Field selection varies for CA 19-9
#     fields = ["name", "sample_id", "test_name", "actual_value", "docstatus"]
#     if test == "CA19-9":
#         fields.append("cross_percent")

#     records = frappe.get_all(
#         "Test Result Entry",
#         filters={"sample_registartion": doc.name, "test_name": test},
#         fields=fields
#     )

#     if not records:
#         return [False, "No records found."]

#     cutoff_value, condition = frappe.db.get_value(
#         "Test Master", {"name": test}, ["cutoff", "condition"]
#     )
#     if not cutoff_value or not condition:
#         return [False, "Cutoff or condition not defined in Test Master"]

#     # Completeness check
#     if test == "CA19-9":
#         incomplete = [r for r in records if not r.cross_percent or r.docstatus != 1]
#     else:
#         incomplete = [r for r in records if not r.actual_value or r.docstatus != 1]

#     if incomplete:
#         return [False, "This test is currently in process and results are not yet submitted."]

#     test_table = test_table_map.get(test)
# if not test_table:
#     return [False, f"No child table mapping defined for {test}"]

# # Append logic
# hbsag_appended = False
# hcv_created = 0
# ca19_9_appended_sample_ids = set()
# hbsag_appended_sample_ids = set()
# table_was_empty = not getattr(doc, test_table)

# for r in records:
#     if test in ["CA72-4", "HBSAGII"]:
#         # ✅ no cutoff check for these two — just append if not already present
#         already_exists = any(row.test_result_entry == r.name for row in getattr(doc, test_table))
#         if already_exists:
#             continue
#         child = doc.append(test_table, {})
#         child.test_result_entry = r.name
#         if test == "HBSAGII":
#             hbsag_appended = True
#             if r.sample_id:
#                 hbsag_appended_sample_ids.add(r.sample_id)
#     else:
#         # cutoff check still applies here — CA 19-9, HIV, HCV
#         value = float(r.cross_percent) if test == "CA19-9" else float(r.actual_value)
#         if ops[condition](value, to_float(cutoff_value)):
#             if table_was_empty:
#                 already_exists = any(row.test_result_entry == r.name for row in getattr(doc, test_table))
#                 if already_exists:
#                     continue
#                 child = doc.append(test_table, {})
#                 child.test_result_entry = r.name
#                 if test == "CA19-9":
#                     ca19_9_appended_sample_ids.add(r.sample_id)
#                 if test in ["AHIV", "HCV Roche"]:
#                     result = make_next_test_entry(doc, test)
#                     if test == "AHIV":
#                         doc.hcv_count = (doc.hcv_count or 0) + result

    # test_table = test_table_map.get(test)
    # if not test_table:
    #     return [False, f"No child table mapping defined for {test}"]

    # # Append logic
    # hbsag_appended = False
    # hcv_created = 0
    # ca19_9_appended_sample_ids = set()   # ✅ new
    # hbsag_appended_sample_ids = set()   # ✅ new

    # # Append logic
    # for r in records:
    #     value = float(r.cross_percent) if test == "CA19-9" else float(r.actual_value)
    #     if ops[condition](value, to_float(cutoff_value)):
    #         if test in ["CA72-4", "HBSAGII"]:
    #             # Always check duplicates, regardless of table emptiness
    #             already_exists = any(row.test_result_entry == r.name for row in getattr(doc, test_table))
    #             if already_exists:
    #                 continue
    #             child = doc.append(test_table, {})
    #             child.test_result_entry = r.name
    #             if test == "HBSAGII":
    #                 hbsag_appended = True
    #                 hbsag_appended_sample_ids.add(r.sample_id)
    #         else:
    #             # For other tests → only append if table is empty AND record not already present
    #             if not getattr(doc, test_table):
    #                 already_exists = any(row.test_result_entry == r.name for row in getattr(doc, test_table))
    #                 if already_exists:
    #                     continue
    #                 child = doc.append(test_table, {})
    #                 child.test_result_entry = r.name
    #                 if test == "CA19-9":
    #                     ca19_9_appended_sample_ids.add(r.sample_id)
    #                 if test in ["AHIV", "HCV Roche"]:
    #                     # make_next_test_entry(doc, test)
    #                     result = make_next_test_entry(doc, test)
    #                     if test == "AHIV":
    #                         doc.hcv_count = (doc.hcv_count or 0) + result
    
    # doc.flags.ignore_version = True
    # doc.save()

    # Next test entry logic
    # if test == "CA19-9":
    #     # make_next_test_entry(doc, test)
    #     ca_72_4_created, hbsag_created = make_next_test_entry(doc, test, sample_ids=ca19_9_appended_sample_ids)   # ✅ not just make_next_test_entry(doc, test)
    #     doc.ca_72_4_and_id_count = (doc.ca_72_4_and_id_count or 0) + ca_72_4_created
    #     doc.hbsag_count = (doc.hbsag_count or 0) + hbsag_created
    
    # if test == "HBSAGII" and hbsag_appended:
    #     # make_next_test_entry(doc, "HBSAGII")
    #     hiv_created = make_next_test_entry(doc, "HBSAGII", sample_ids=hbsag_appended_sample_ids)   # ✅
    #     doc.hiv_count = (doc.hiv_count or 0) + hiv_created
    
    # safe_save(doc)

    # return [True, "Results appended successfully.", {
    #     "cutoff": cutoff_value,
    #     "condition": condition,
    #     "type": "individual"
    # }]

#POOL LOGIC FUNCTION
@frappe.whitelist()
def fetch_and_append_pool_results(name):
    frappe.db.sql("SELECT name FROM `tabSample Registration` WHERE name=%s FOR UPDATE", (name,))   # ✅ add this line
    doc = frappe.get_doc("Sample Registration", name)

    if doc.get("custom_screening_state") and getattr(frappe.local, "request", None):
        return [False, "Screening is managed automatically by the server."]


    records = frappe.get_all(
        "Test Result Entry",
        filters={"sample_registartion": doc.name, "pool_no": ["!=", ""], "docstatus": ["!=", 2]},
        fields=["name", "sample_id", "pool_no", "test_name", "actual_value", "docstatus"]
    )
    if not records:
        return [False, "No records found."]

    # Group records by pool_no
    pools = {}
    for rec in records:
        if rec.docstatus != 1 or rec.actual_value is None or str(rec.actual_value).strip() == "":
            return [False, "Pool tests are currently in process and results are not yet submitted."]
        pools.setdefault(rec.pool_no, []).append(rec)

    # Build a set of existing pool_nos in child table for O(1) duplicate checks
    existing_pool_nos = {row.pool_no for row in doc.pool_result}

    for pool_no, pool_records in pools.items():
        # Skip if already appended
        if pool_no in existing_pool_nos:
            continue

        # Get start/end sample IDs from pool_registration child table
        reg_row = next((row for row in doc.pool_details if row.pool_no == pool_no), None)
        if not reg_row:
            continue

        # Collect all test values
        test_values = {rec.test_name: rec.actual_value for rec in pool_records}

        # Short-circuit cutoff check: stop at first failing test
        out_of_range = False
        for rec in pool_records:
            cutoff_value, condition = frappe.db.get_value(
                "Test Master", {"name": rec.test_name}, ["cutoff", "condition"]
            )
            if cutoff_value and condition:
                if ops[condition](float(rec.actual_value), to_float(cutoff_value)):
                    out_of_range = True
                    break  # ✅ stop checking further tests

        # Append only if at least one test failed
        if out_of_range:
            poolchild = doc.append("pool_result", {})
            poolchild.pool_no = pool_no
            poolchild.start_sample_id = reg_row.start_sample_id
            poolchild.end_sample_id = reg_row.end_sample_id
            # assign all six test values
            poolchild.cea_activity_roche = test_values.get("CEA Pool")
            poolchild.ca_125_activity_roche = test_values.get("CA125 Pool")
            poolchild.ca_72_4_activity_roche = test_values.get("CA72-4 Pool")
            poolchild.hbsag_roche_pool = test_values.get("HBSAGII Pool")
            poolchild.hiv_roche_pool = test_values.get("AHIV Pool")
            poolchild.ahcv_roche_pool = test_values.get("A HCV2 Pool")

    # doc.reload()

    # doc.flags.ignore_version = True
    # doc.save(ignore_permissions=True)
    count = make_sample_test_entry(doc)

    # Sort all result child tables
    sort_result_child_tables(doc)

    # doc.pool_sample_count=count
    doc.pool_sample_count = (doc.pool_sample_count or 0) + count
    safe_save(doc, ignore_permissions=True)
    
    return [True, "Pool results appended successfully.", {"type": "pool"}]

def is_marker_positive(test_name, actual_value):
    if actual_value is None or actual_value == "":
        return False

    value = float(actual_value)

    # Convert CA125 and CEA values before cutoff comparison
    if test_name in ("CA125", "CEA"):
        value = value / 1000.0

    cutoff, condition = frappe.db.get_value(
        "Test Master",
        test_name,
        ["cutoff", "condition"]
    )

    if cutoff is None or not condition:
        frappe.throw(
            f"Cutoff configuration missing for {test_name}"
        )

    operators = {
        ">": operator.gt,
        ">=": operator.ge,
        "<": operator.lt,
        "<=": operator.le,
        "==": operator.eq,
    }

    if condition not in operators:
        frappe.throw(
            f"Invalid cutoff condition for {test_name}: {condition}"
        )

    return operators[condition](value, float(cutoff))

#SAMPLE TEST ENTRY OF INDIVIDUAL POOL SAMPLES
@frappe.whitelist()
def fetch_and_append_individual_pool_results(name):
    frappe.db.sql("SELECT name FROM `tabSample Registration` WHERE name=%s FOR UPDATE", (name,))   # ✅ add this line
    doc = frappe.get_doc("Sample Registration", name)

    if doc.get("custom_screening_state") and getattr(frappe.local, "request", None):
        return [False, "Screening is managed automatically by the server."]


    records = frappe.get_all(
        "Test Result Entry",
        filters={
            "sample_registartion": doc.name,
            "dilution": ["!=", ""],
            "sample_id": ["!=", ""],
            "docstatus": ["!=", 2]
        },
        fields=["name", "sample_id", "pool_no", "test_name", "actual_value", "docstatus"]
    )
    records = [r for r in records if not r.pool_no]

    if not records:
        return [False, "No records found."]

    # Check completeness
    incomplete = [rec for rec in records if (rec.actual_value is None or str(rec.actual_value).strip() == "") or rec.docstatus != 1]
    if incomplete:
        return [False, "Individual Pool Sample tests are currently in process and results are not yet submitted."]

    # ✅ Only proceed if child table is empty
    if not getattr(doc, "pool_sample_result"):
        # Group records by sample_id
        samples = {}
        for rec in records:
            samples.setdefault(rec.sample_id, []).append(rec)

        for sample_id, sample_records in samples.items():
            out_of_range = False
            test_values = {}

            # Collect all test values and check cutoff
            for rec in sample_records:
                cutoff_value, condition = frappe.db.get_value(
                    "Test Master", {"name": rec.test_name}, ["cutoff", "condition"]
                )
                if cutoff_value and condition:
                    # if ops[condition](float(rec.actual_value), to_float(cutoff_value)):
                    # if is_marker_positive(rec.test_name, rec.actual_value):
                    #     out_of_range = True
                    # Only cancer markers determine CA19-9 eligibility.
                    if rec.test_name in ("CA125", "CEA", "CA72-4"):
                        if is_marker_positive(rec.test_name, rec.actual_value):
                            out_of_range = True
                test_values[rec.test_name] = rec.actual_value

            # Append only if at least one test is out of cutoff
            if out_of_range:
                poolchild = doc.append("pool_sample_result", {})
                poolchild.sample_id = sample_id
                poolchild.cea_activity_roche = test_values.get("CEA", "NA")
                poolchild.ca_125_activity_roche = test_values.get("CA125", "NA")
                poolchild.ca_72_4_activity_roche = test_values.get("CA72-4", "NA")
                poolchild.hbsag_roche = test_values.get("HBSAGII", "NA")
                poolchild.hiv_roche = test_values.get("AHIV", "NA")
                poolchild.ahcv_roche = test_values.get("A HCV2", "NA")

        doc.flags.ignore_version = True
        # doc.save(ignore_permissions=True)
        created_count = make_next_test_entry(doc, "CA15-3 2")
        doc.ca_19_9_count = (doc.ca_19_9_count or 0) + created_count

        # Sort all result child tables
        sort_result_child_tables(doc)

        safe_save(doc, ignore_permissions=True)
    # make_next_test_entry(doc, "CA15-3 2")
    return [True, "Individual pool sample results appended successfully.", {"type": "individual"}]



#TEST RESULT ENTRY FOR INDIVIDUAL POOL SAMPLE IDs
def make_sample_test_entry(doc):
    # Always get latest Sample Registration
    # doc = frappe.get_doc(
    #     "Sample Registration",
    #     name
    # )

    created_count = 0
    for pool in doc.pool_result:
        matched_row = next((row for row in doc.pool_details if row.pool_no == pool.pool_no), None)
        if not matched_row:
            frappe.logger().info(f"No Pool No match found for {pool.pool_no}")
            continue

        def split_id(sample_id):
            match = re.match(r"^(.*?)(\d+)$", sample_id.strip())
            if not match:
                frappe.throw(f"Invalid Sample ID format: {sample_id}")
            prefix, num = match.groups()
            return prefix, int(num), len(match.group(2))

        start_prefix, start_num, width = split_id(matched_row.start_sample_id)
        end_prefix, end_num, _ = split_id(matched_row.end_sample_id)

        if start_prefix != end_prefix:
            frappe.throw("Start and End Sample ID prefixes must match.")
        if start_num > end_num:
            frappe.throw("Start Sample ID cannot be greater than End Sample ID.")

        sample_ids = [f"{start_prefix}{str(i).zfill(width)}" for i in range(start_num, end_num + 1)]

        invalid_keys = get_invalid_sample_keys(doc)
        sample_ids = [s for s in sample_ids if _sample_key(s) not in invalid_keys]

        test_map = {
            "cea_activity_roche": "CEA Pool",
            "ca_125_activity_roche": "CA125 Pool",
            "ca_72_4_activity_roche": "CA72-4 Pool",
            "hbsag_roche_pool": "HBSAGII Pool",
            "hiv_roche_pool": "AHIV Pool",
            "ahcv_roche_pool": "A HCV2 Pool"
        }

        for fieldname, pool_test_name in test_map.items():
            value = getattr(pool, fieldname, None)
            if not value:
                continue

            cutoff_value, condition = frappe.db.get_value("Test Master", {"name": pool_test_name}, ["cutoff", "condition"])
            if not cutoff_value or not condition:
                continue

            if ops[condition](float(value), to_float(cutoff_value)):
                # Use consistent actual test name
                if pool_test_name in ["HBSAGII Pool", "AHIV Pool", "A HCV2 Pool", "CA72-4 Pool", "CEA Pool", "CA125 Pool"]:
                    actual_test_name = id_individual_tests[pool_test_name]
                else:
                    actual_test_name = pool_test_name

                for sample_id in sample_ids:
                    exists = frappe.db.exists(
                        "Test Result Entry",
                        {"sample_registartion": doc.name, "sample_id": sample_id, "test_name": actual_test_name}
                    )
                    if not exists:
                        new_entry = frappe.get_doc({
                            "doctype": "Test Result Entry",
                            "sample_registartion": doc.name,
                            "sample_id": sample_id,
                            "test_name": actual_test_name,
                            # "dilution": "10 DIL",
                            "dilution": get_test_dilution(doc, actual_test_name, "10 DIL"),
                            "volume_after_qc": doc.volume_after_qc
                        })
                        new_entry.insert(ignore_permissions=True)
                        created_count += 1  # ✅ increment only when inserted

    # Reload latest parent document
    # doc.reload()

    # ✅ Save count once at the end
    # doc.db_set("pool_sample_count", created_count, update_modified=False)
    # doc.pool_sample_count = created_count
    
    # doc.flags.ignore_version = True
    # doc.save(ignore_permissions=True)
    safe_save(doc, ignore_permissions=True)
    return created_count


#TEST RESULT ENTRY FOR INDIVIDUAL SAMPLES FOR NEXT TEST
def make_next_test_entry(doc, current_test_name, sample_ids=None):

    # doc = frappe.get_doc("Sample Registration", name)

    created_count = 0
    ca_72_4_created = 0
    hbsag_created = 0
    hiv_created = 0
    hcv_created = 0
    unique_entries = get_unique_entries(doc)

    for profile in doc.test_profile:
        profile_doc = frappe.get_doc("Profile Master", profile.profile)
        child_table = getattr(profile_doc, "individual_sample_tests", [])

        for idx, row in enumerate(child_table):
            if row.test_name == current_test_name:

                # CA 15-3 → create next row
                if current_test_name == "CA15-3 2":
                    if idx + 1 < len(child_table):
                        next_row = child_table[idx + 1]
                        # ------------------------------------------
                        # First add sample_id_list
                        # ------------------------------------------

                        for sample in unique_entries:

                            sample_exists = any(
                                child.sample_id == sample
                                for child in doc.sample_id_list
                            )

                            if not sample_exists:

                                sampleTable = doc.append(
                                    "sample_id_list",
                                    {}
                                )

                                sampleTable.sample_id = sample

                        # ------------------------------------------
                        # Save parent after adding sample_id_list
                        # ------------------------------------------

                        # doc.save(
                        #     ignore_permissions=True
                        # )

                        # Sort all result child tables
                        sort_result_child_tables(doc)
                        
                        safe_save(doc, ignore_permissions=True)

                        # IMPORTANT: reload after save before continuing
                        doc.reload()
                        
                        for sample in unique_entries:
                            if not frappe.db.exists("Test Result Entry", {
                                "sample_registartion": doc.name,
                                "sample_id": sample,
                                "test_name": next_row.test_name
                            }):
                                # sampleTable = doc.append("sample_id_list", {})
                                # sampleTable.sample_id = sample
                                
                                new_entry = frappe.get_doc({
                                    "doctype": "Test Result Entry",
                                    "sample_registartion": doc.name,
                                    "sample_id": sample,
                                    "test_name": next_row.test_name,
                                    "volume_after_qc": doc.volume_after_qc
                                })
                                new_entry.insert(ignore_permissions=True)
                                created_count += 1

                # CA 19-9 → create next two rows
                elif current_test_name == "CA19-9":

                    if idx + 1 < len(child_table):
                        next_tests = child_table[idx + 1: idx + 3]

                        # ✅ Deduplicate sample IDs
                        # sample_ids = {row.sample_id for row in doc.ca_19_9_test_result if row.sample_id}
                        if sample_ids is None:   # ✅ fallback for any other caller
                            sample_ids = {row.sample_id for row in doc.ca_19_9_test_result if row.sample_id}

                        for test in next_tests:
                            for sample_id in sample_ids:
                                if test.test_name == "HBSAGII":
                                    if not frappe.db.exists("Test Result Entry", {
                                        "sample_registartion": doc.name,
                                        "sample_id": sample_id,
                                        "test_name": test.test_name,
                                        "dilution": ["in", ["10 DIL", ""]],
                                        "docstatus": ["!=", 2]
                                    }):
                                        new_entry = frappe.get_doc({
                                            "doctype": "Test Result Entry",
                                            "sample_registartion": doc.name,
                                            "sample_id": sample_id,
                                            "test_name": test.test_name,
                                            "volume_after_qc": doc.volume_after_qc
                                        })
                                        new_entry.insert(ignore_permissions=True)
                                        hbsag_created += 1

                                else:
                                    if not frappe.db.exists("Test Result Entry", {
                                        "sample_registartion": doc.name,
                                        "sample_id": sample_id,
                                        "test_name": test.test_name,
                                        "dilution": ""
                                    }):
                                        new_entry = frappe.get_doc({
                                            "doctype": "Test Result Entry",
                                            "sample_registartion": doc.name,
                                            "sample_id": sample_id,
                                            "test_name": test.test_name,
                                            "volume_after_qc": doc.volume_after_qc
                                        })
                                        new_entry.insert(ignore_permissions=True)
                                        ca_72_4_created += 1

                # HBSAGII → create next row
                elif current_test_name == "HBSAGII":
                    if idx + 1 < len(child_table):
                        next_row = child_table[idx + 1]
                        hbsag_cutoff_value, hbsag_condition = frappe.db.get_value(
                            "Test Master", {"name": "HBSAGII"}, ["cutoff", "condition"]
                        )

                        # ✅ from previous runs — only keep sample_ids whose actual_value was out of cutoff
                        saved_hbsag_sample_ids = set()
                        if hbsag_cutoff_value and hbsag_condition:
                            for row in doc.ca_72_4_and_id_result:
                                if row.test_name == "HBSAGII" and row.sample_id and row.test_result_entry:
                                    actual_value = frappe.db.get_value("Test Result Entry", row.test_result_entry, "actual_value")
                                    if actual_value and ops[hbsag_condition](float(actual_value), to_float(hbsag_cutoff_value)):
                                        saved_hbsag_sample_ids.add(row.sample_id)

                        hbsag_sample_ids = saved_hbsag_sample_ids | (sample_ids or set())
                        # ✅ sample_ids already saved and fetched from previous runs
                        # saved_hbsag_sample_ids = {
                        #     row.sample_id for row in doc.ca_72_4_and_id_result
                        #     if row.test_name == "HBSAGII" and row.sample_id
                        # }

                        # # ✅ union with sample_ids passed in from this run's just-appended (not yet saved) rows
                        # hbsag_sample_ids = saved_hbsag_sample_ids | (sample_ids or set())
                        for sample in hbsag_sample_ids:
                            if not frappe.db.exists("Test Result Entry", {
                                "sample_registartion": doc.name,
                                "sample_id": sample,
                                "test_name": next_row.test_name,
                                "dilution": ""
                            }):
                                new_entry = frappe.get_doc({
                                    "doctype": "Test Result Entry",
                                    "sample_registartion": doc.name,
                                    "sample_id": sample,
                                    "test_name": next_row.test_name,
                                    "volume_after_qc": doc.volume_after_qc
                                })
                                new_entry.insert(ignore_permissions=True)
                                hiv_created += 1

                # AHIV → create next row
                elif current_test_name == "AHIV":
                    if idx + 1 < len(child_table):
                        next_row = child_table[idx + 1]
                        hiv_sample_ids = (
                            set(sample_ids)
                            if sample_ids is not None
                            else {
                                row.sample_id
                                for row in doc.hiv_result
                                if row.sample_id
                            }
                        )

                        for sample_id in hiv_sample_ids:
                            if not frappe.db.exists("Test Result Entry", {
                                "sample_registartion": doc.name,
                                "sample_id": sample_id,
                                "test_name": next_row.test_name,
                                "dilution": ""
                            }):
                                new_entry = frappe.get_doc({
                                    "doctype": "Test Result Entry",
                                    "sample_registartion": doc.name,
                                    "sample_id": sample_id,
                                    "test_name": next_row.test_name,
                                    "volume_after_qc": doc.volume_after_qc
                                })
                                new_entry.insert(ignore_permissions=True)
                                hcv_created += 1
    # Get latest version before updating counters
    # doc.reload()
    # ✅ Update counts after all inserts
    if current_test_name == "CA15-3 2":
        # doc.ca_19_9_count = (doc.ca_19_9_count or 0) + created_count
        return created_count
    elif current_test_name == "CA19-9":
        # doc.ca_72_4_and_id_count = (doc.ca_72_4_and_id_count or 0) + ca_72_4_created
        # doc.hbsag_count = (doc.hbsag_count or 0) + hbsag_created
        return ca_72_4_created, hbsag_created
    elif current_test_name == "HBSAGII":
        # doc.hiv_count = (doc.hiv_count or 0) + hiv_created
        return hiv_created
    elif current_test_name == "AHIV":
        # doc.hcv_count = (doc.hcv_count or 0) + hcv_created
        return hcv_created

    # doc.flags.ignore_version = True
    # doc.save(ignore_permissions=True)
    # safe_save(doc, ignore_permissions=True)
    return created_count


#GET UNIQUE SAMPLE IDs FOR CA 19-9
def get_unique_entries(doc):
    entries = set()

    # ✅ Only loop if ca_15_3_result has rows
    if getattr(doc, "ca_15_3_result", []):
        for row in doc.ca_15_3_result:
            if row.test_result_entry:
                entries.add(row.sample_id)

    # ✅ Only loop if pool_sample_result has rows
    if getattr(doc, "pool_sample_result", []):
        for row in doc.pool_sample_result:
            entries.add(row.sample_id)

    return list(entries)


#------------------------------------------------------------------#
#----------------------FINAL CANCER FLUID CODE---------------------#
#------------------------------------------------------------------#
#GET ACTUAL VALUE FOR A SPECIFIC TEST FROM TEST RESULT ENTRY
# def get_actual_value(doc, test_name, sample_id=None, pool_no=None, dilution_present=None):
#     filters = {"sample_registartion": doc.name, "test_name": test_name}
#     if sample_id is not None:
#         filters["sample_id"] = sample_id
#     if pool_no is not None:
#         filters["pool_no"] = pool_no
#     if dilution_present is True:
#         filters["dilution"] = ["!=", ""]
#     elif dilution_present is False:
#         filters["dilution"] = ["in", ["", None]]
#     return frappe.db.get_value("Test Result Entry", filters, "actual_value")

# #PER-TEST RESULT (INDIVIDUAL) — returns Positive / Negative / NA for one test
# def get_individual_test_result(doc, sample_id, test_name):
#     entry = frappe.db.get_value(
#         "Test Result Entry",
#         {"sample_registartion": doc.name, "sample_id": sample_id, "test_name": test_name},
#         "actual_value"
#     )
#     if not entry:
#         return "NA"

#     cutoff_value, condition = frappe.db.get_value("Test Master", {"name": test_name}, ["cutoff", "condition"])
#     if not cutoff_value or not condition:
#         return "NA"

#     if ops[condition](float(entry), to_float(cutoff_value)):
#         return "Positive"   # ✅ out of cutoff → Positive now
#     return "Negative"


# #PER-TEST RESULT (POOL) — returns Positive / Negative / NA for one test
# def get_pool_test_result(doc, pool_no, test_name):
#     entry = frappe.db.get_value(
#         "Test Result Entry",
#         {"sample_registartion": doc.name, "pool_no": pool_no, "test_name": test_name},
#         "actual_value"
#     )
#     if not entry:
#         return "NA"

#     cutoff_value, condition = frappe.db.get_value("Test Master", {"name": test_name}, ["cutoff", "condition"])
#     if not cutoff_value or not condition:
#         return "NA"

#     if ops[condition](float(entry), to_float(cutoff_value)):
#         return "Positive"
#     return "Negative"


class _SummaryResultCache:

    def __init__(self, doc):

        self.registration = doc.name
        self.entries = {}
        self.ambiguous = set()
        self.fallback = False

        base = {
            "sample_registartion": doc.name,
            "docstatus": 1
        }

        fields = [
            "sample_id", "pool_no", "test_name",
            "actual_value", "cross_percent",
            "docstatus", "modified"
        ]

        for mode in (None, True, False):

            filters = dict(base)

            if mode is True:
                filters["dilution"] = ["!=", ""]

            elif mode is False:
                filters["dilution"] = ["in", ["", None]]

            rows = frappe.get_all(
                "Test Result Entry",
                filters=filters,
                fields=fields,
                order_by="docstatus desc, modified desc",
                limit_page_length=0
            )

            for row in rows:

                for field in ("sample_id", "pool_no"):

                    identifier = row.get(field)

                    if identifier is None:
                        continue

                    key = (
                        field,
                        identifier,
                        row.test_name,
                        mode
                    )

                    existing = self.entries.get(key)

                    if existing is None:
                        self.entries[key] = row

                    elif existing.modified == row.modified:
                        self.ambiguous.add(key)

        masters = frappe.get_all(
            "Test Master",
            fields=["name", "cutoff", "condition"],
            limit_page_length=0
        )

        self.cutoffs = {
            row.name: (row.cutoff, row.condition)
            for row in masters
        }

        self.aliases = {}

        for key in self.entries:

            field, identifier, test_name, mode = key

            normalized = (
                field,
                str(identifier).rstrip().casefold(),
                str(test_name).rstrip().casefold(),
                mode
            )

            self.aliases.setdefault(
                normalized, set()
            ).add(key)

        # Conservative fallback for identifiers outside
        # the simple ASCII matching domain.

        self.fallback = any(
            not str(key[1]).isascii()
            or not str(key[2]).isascii()
            for key in self.entries
        )

    def get_entry(
        self,
        filters,
        fieldname="actual_value",
        as_dict=False
    ):

        def original():
            return _get_active_test_entry(
                filters,
                fieldname=fieldname,
                as_dict=as_dict
            )

        if filters.get("sample_registartion") != self.registration:
            return original()

        if self.fallback:
            return original()

        mode = None

        if filters.get("dilution") == ["!=", ""]:
            mode = True

        elif filters.get("dilution") == ["in", ["", None]]:
            mode = False

        elif "dilution" in filters:
            return original()

        field = (
            "sample_id" if "sample_id" in filters
            else "pool_no"
        )

        expected = {
            "sample_registartion",
            field,
            "test_name"
        }

        if "dilution" in filters:
            expected.add("dilution")

        if set(filters) != expected:
            return original()

        identifier = filters[field]
        test_name = filters["test_name"]

        if (
            not str(identifier).isascii()
            or not str(test_name).isascii()
        ):
            return original()

        key = (
            field,
            identifier,
            test_name,
            mode
        )

        normalized = (
            field,
            str(identifier).rstrip().casefold(),
            str(test_name).rstrip().casefold(),
            mode
        )

        aliases = self.aliases.get(normalized, set())

        if aliases and aliases != {key}:
            return original()

        if key in self.ambiguous:
            return original()

        row = self.entries.get(key)

        if row is None:
            return None

        if as_dict:
            return frappe._dict({
                "actual_value": row.actual_value,
                "cross_percent": row.cross_percent,
                "docstatus": row.docstatus
            })

        if fieldname not in row:
            return original()

        return row.get(fieldname)

    def get_cutoff(self, test_name):

        if test_name in self.cutoffs:
            return self.cutoffs[test_name]

        return frappe.db.get_value(
            "Test Master",
            {"name": test_name},
            ["cutoff", "condition"]
        )


def get_actual_value(doc, test_name, sample_id=None, pool_no=None, dilution_present=None, cache=None):
    filters = {"sample_registartion": doc.name, "test_name": test_name}
    if sample_id is not None:
        filters["sample_id"] = sample_id
    if pool_no is not None:
        filters["pool_no"] = pool_no
    if dilution_present is True:
        filters["dilution"] = ["!=", ""]
    elif dilution_present is False:
        filters["dilution"] = ["in", ["", None]]
    lookup = cache.get_entry if cache else _get_active_test_entry
    return lookup(filters, fieldname="actual_value")


def get_individual_test_result(doc, sample_id, test_name, cache=None):
    lookup = cache.get_entry if cache else _get_active_test_entry
    entry = lookup(
        {"sample_registartion": doc.name, "sample_id": sample_id, "test_name": test_name},
        fieldname="actual_value",
    )
    if entry in (None, ""):
        return "NA"

    cutoff_value, condition = (
        cache.get_cutoff(test_name) if cache else
        frappe.db.get_value("Test Master", {"name": test_name}, ["cutoff", "condition"])
    )
    if not cutoff_value or not condition:
        return "NA"

    if ops[condition](float(entry), to_float(cutoff_value)):
        return "Positive"
    return "Negative"


def get_pool_test_result(doc, pool_no, test_name, cache=None):
    lookup = cache.get_entry if cache else _get_active_test_entry
    entry = lookup(
        {"sample_registartion": doc.name, "pool_no": pool_no, "test_name": test_name},
        fieldname="actual_value",
    )
    if entry in (None, ""):
        return "NA"

    cutoff_value, condition = (
        cache.get_cutoff(test_name) if cache else
        frappe.db.get_value("Test Master", {"name": test_name}, ["cutoff", "condition"])
    )
    if not cutoff_value or not condition:
        return "NA"

    if ops[condition](float(entry), to_float(cutoff_value)):
        return "Positive"
    return "Negative"

# #ID TESTING RESULT (INDIVIDUAL) — HBsAg / HIV / AHCV
# def get_individual_id_testing(doc, sample_id):
#     id_tests = ["HBSAGII", "AHIV", "A HCV2"]
#     entries = frappe.get_all(
#         "Test Result Entry",
#         filters={"sample_registartion": doc.name, "sample_id": sample_id, "test_name": ["in", id_tests]},
#         fields=["test_name", "actual_value"]
#     )
#     if not entries:
#         return "NA"
#     for e in entries:
#         if not e.actual_value:
#             continue
#         cutoff_value, condition = frappe.db.get_value("Test Master", {"name": e.test_name}, ["cutoff", "condition"])
#         if cutoff_value and condition:
#             if ops[condition](float(e.actual_value), to_float(cutoff_value)):
#                 return "Positive"
#     return "Negative"


# #ID TESTING RESULT (POOL) — HBsAg Pool / HIV Pool / AHCV Pool
# def get_pool_id_testing(doc, pool_no):
#     id_tests = ["HBSAGII Pool", "AHIV Pool", "A HCV2 Pool"]
#     entries = frappe.get_all(
#         "Test Result Entry",
#         filters={"sample_registartion": doc.name, "pool_no": pool_no, "test_name": ["in", id_tests]},
#         fields=["test_name", "actual_value"]
#     )
#     if not entries:
#         return "NA"
#     for e in entries:
#         if not e.actual_value:
#             continue
#         cutoff_value, condition = frappe.db.get_value("Test Master", {"name": e.test_name}, ["cutoff", "condition"])
#         if cutoff_value and condition:
#             if ops[condition](float(e.actual_value), to_float(cutoff_value)):
#                 return "Positive"
#     return "Negative"

def _get_active_test_entry(filters, fieldname="actual_value", as_dict=False):
    active_filters = dict(filters)
    active_filters["docstatus"] = 1

    rows = frappe.get_all(
        "Test Result Entry",
        filters=active_filters,
        fields=["actual_value", "cross_percent", "docstatus"] if as_dict else [fieldname],
        order_by="docstatus desc, modified desc",
        limit_page_length=1,
    )
    if not rows:
        return None
    return rows[0] if as_dict else rows[0].get(fieldname)

#BUILD INDIVIDUAL SAMPLE RESULT TABLE — cancer_fluid_result
def build_cancer_fluid_result(doc, cache=None):
    if cache is None:
        cache = _SummaryResultCache(doc)
    doc.cancer_fluid_result = []

    sample_ids = frappe.get_all(
        "Test Result Entry",
        filters={"sample_registartion": doc.name, "sample_id": ["!=", ""]},
        pluck="sample_id"
    )
    sample_ids = sorted(set(sample_ids))

    today = nowdate()
    now_time = nowtime()

    for sample_id in sample_ids:
        row = doc.append("cancer_fluid_result", {})
        row.minipool_no = sample_id
        row.date_of_sampling = doc.date_and_time   # ⚠️ confirm fieldname
        row.sample_count = 1
        row.volume = ""
        row.bmf = "Cancer Fluid"
        row.registration_no = doc.name
        row.date_of_result_release = today
        row.time_of_result_release = now_time
        row.qc_results = sample_id
        row.marker = ""

        # row.id_testing = get_individual_id_testing(doc, sample_id)

        row.hbsag = get_individual_test_result(doc, sample_id, "HBSAGII", cache=cache)
        row.hiv = get_individual_test_result(doc, sample_id, "AHIV", cache=cache)
        row.hcv = get_individual_test_result(doc, sample_id, "A HCV2", cache=cache)

        ca_15_3_value = get_actual_value(doc, "CA15-3 2", sample_id=sample_id, cache=cache)
        row.ca_15_3_uml = ca_15_3_value if ca_15_3_value else "NA"

        # ca_19_9_entry = frappe.db.get_value(
        #     "Test Result Entry",
        #     {"sample_registartion": doc.name, "sample_id": sample_id, "test_name": "CA19-9"},
        #     ["actual_value", "cross_percent"], as_dict=True
        # )
        ca_19_9_entry = cache.get_entry(
            {"sample_registartion": doc.name, "sample_id": sample_id, "test_name": "CA19-9"},
            as_dict=True,
        )
        
        row.ca_19_9_uml = ca_19_9_entry.actual_value if ca_19_9_entry and ca_19_9_entry.actual_value else "NA"
        row._contamination_wrt_ca_15_3 = ca_19_9_entry.cross_percent if ca_19_9_entry and ca_19_9_entry.cross_percent else "NA"

        ca_125_value = get_actual_value(doc, "CA125", sample_id=sample_id, dilution_present=True, cache=cache)
        row.ca_125_kuml = ca_125_value if ca_125_value else "NA"

        cea_value = get_actual_value(doc, "CEA", sample_id=sample_id, dilution_present=True, cache=cache)
        row.cea_mgl = cea_value if cea_value else "NA"

        ca_72_4_pool_stage = get_actual_value(doc, "CA72-4", sample_id=sample_id, dilution_present=True, cache=cache)
        row.ca_72_4_uml = ca_72_4_pool_stage if ca_72_4_pool_stage else "NA"

        row.ca_125_kuml_eliza = ""
        row.quantitation_results_for_crp = ""
        row.date_of_result_release_for_ca_125 = ""
        row.time_of_result_release_for_ca_125 = ""

        ca_72_4_next_stage = get_actual_value(doc, "CA72-4", sample_id=sample_id, dilution_present=False, cache=cache)
        row.ca_72_4_uml_i = ca_72_4_next_stage if ca_72_4_next_stage else "NA"

    return doc


#BUILD POOL RESULT TABLE — cf_pool_result
def build_cf_pool_result(doc, cache=None):
    if cache is None:
        cache = _SummaryResultCache(doc)
    doc.cf_pool_result = []

    pool_nos = frappe.get_all(
        "Test Result Entry",
        filters={"sample_registartion": doc.name, "pool_no": ["!=", ""]},
        pluck="pool_no"
    )
    pool_nos = sorted(set(pool_nos))

    today = nowdate()
    now_time = nowtime()

    for pool_no in pool_nos:
        reg_row = next((r for r in doc.pool_details if r.pool_no == pool_no), None)

        sample_count = 0
        if reg_row and reg_row.start_sample_id and reg_row.end_sample_id:
            match_start = re.match(r"^(.*?)(\d+)$", reg_row.start_sample_id.strip())
            match_end = re.match(r"^(.*?)(\d+)$", reg_row.end_sample_id.strip())
            if match_start and match_end:
                sample_count = int(match_end.group(2)) - int(match_start.group(2)) + 1

        row = doc.append("cf_pool_result", {})
        row.pool_no = pool_no
        row.date_of_sampling = doc.date_and_time   # ⚠️ confirm fieldname
        row.sample_count = sample_count
        row.volume = ""
        row.bmf = "Cancer Fluid"
        row.registration_no = doc.name
        row.date_of_result_release = today
        row.time_of_result_release = now_time
        row.qc_results = ""   # ⚠️ confirm what this should be for pool rows
        row.marker = ""

        # row.id_testing = get_pool_id_testing(doc, pool_no)
        row.hbsag = get_pool_test_result(doc, pool_no, "HBSAGII Pool", cache=cache)
        row.hiv = get_pool_test_result(doc, pool_no, "AHIV Pool", cache=cache)
        row.hcv = get_pool_test_result(doc, pool_no, "A HCV2 Pool", cache=cache)

        ca_125_value = get_actual_value(doc, "CA125 Pool", pool_no=pool_no, dilution_present=True, cache=cache)
        row.ca_125 = ca_125_value if ca_125_value else "NA"

        cea_value = get_actual_value(doc, "CEA Pool", pool_no=pool_no, dilution_present=True, cache=cache)
        row.cea = cea_value if cea_value else "NA"

        ca_72_4_value = get_actual_value(doc, "CA72-4 Pool", pool_no=pool_no, dilution_present=True, cache=cache)
        row.ca_72_4 = ca_72_4_value if ca_72_4_value else "NA"

    return doc


#BUILD FINAL SUMMARY TABLES — ONLY WHEN WAITING STATUS IS COMPLETED
@frappe.whitelist()
def build_final_summary_tables(name):
    frappe.db.sql("SELECT name FROM `tabSample Registration` WHERE name=%s FOR UPDATE", (name,))
    doc = frappe.get_doc("Sample Registration", name)

    if doc.get("custom_screening_state"):
        import json

        state = json.loads(doc.custom_screening_state)

        required = {
            "ca15", "pool", "pool_individual",
            "ca19", "ca72", "hbsag", "hiv", "hcv"
        }

        completed = set(state.get("completed", {}))
        pending = required - completed

        if state.get("version") != 1:
            return [False, "Invalid screening state. Contact administrator."]

        if pending:
            return [False, "Screening is incomplete. Pending stages: " + ", ".join(sorted(pending))]

    if doc.waiting_status != "Completed":
        return [False, "Results are not yet complete. Summary tables can only be generated once waiting status is 'Completed'."]

    cache = _SummaryResultCache(doc)
    build_cancer_fluid_result(doc, cache=cache)
    build_cf_pool_result(doc, cache=cache)

    safe_save(doc, ignore_permissions=True)

    return [True, "Summary tables generated successfully.", {}]


#------------------------------------------------------------------#
#----------------------EXCEL EXPORT BUTTON CODE--------------------#
#------------------------------------------------------------------#
#EXPORT FINAL RESULT TABLES TO A SINGLE EXCEL FILE, TWO SHEETS
@frappe.whitelist()
def export_final_result_excel(name):
    doc = frappe.get_doc("Sample Registration", name)

    if not doc.cancer_fluid_result and not doc.cf_pool_result:
        return [False, "No summary data found. Generate the summary tables first."]

    def convert_excel_value(value, factor=1):
        """Convert numeric source values to Excel reporting units."""
        if value in (None, "", "NA"):
            return value
        try:
            return float(value) * factor
        except (TypeError, ValueError):
            return value

    excel_factors = {
        "cea_mgl": 0.001,       # ng/mL -> mg/L
        "cea": 1.0,           # Pool ng/mL -> mg/L
        "ca_125_kuml": 0.001,   # U/mL -> KU/mL
        "ca_125": 1.0,        # Pool U/mL -> KU/mL
    }

    wb = openpyxl.Workbook()
    two_decimal_fields = {
        "ca_15_3_uml",
        "ca_19_9_uml",
        "_contamination_wrt_ca_15_3",
        "ca_125_kuml",
        "ca_125_kuml_eliza",
        "cea_mgl",
        "ca_72_4_uml",
        "ca_72_4_uml_i",
        "quantitation_results_for_crp",
        "ca_125",
        "cea",
        "ca_72_4",
    }

    header_font = Font(name="Arial", bold=True)
    body_font = Font(name="Arial")

    # ---- Sheet 1: Individual Sample Result ----
    ws1 = wb.active
    ws1.title = "Individual Result"

    individual_columns = [
        ("minipool_no", "MiniPool No"),
        ("date_of_sampling", "Date of Sampling"),
        ("sample_count", "Sample Count"),
        ("volume", "Volume"),
        ("bmf", "BMF"),
        ("registration_no", "Registration No"),
        ("date_of_result_release", "Date of Result Release"),
        ("time_of_result_release", "Time of Result Release"),
        ("qc_results", "QC Results"),
        ("marker", "Marker"),
        ("hbsag", "HBsAg"),
        ("hiv", "HIV"),
        ("hcv", "HCV"),
        ("ca_15_3_uml", "CA 15-3 (U/mL)"),
        ("ca_19_9_uml", "CA 19-9 (U/mL)"),
        ("_contamination_wrt_ca_15_3", "% Contamination w.r.t CA 15-3"),
        ("ca_125_kuml", "CA 125 (KU/mL)"),
        ("cea_mgl", "CEA (mg/L)"),
        ("ca_72_4_uml", "CA 72-4 (U/mL)"),
        ("ca_125_kuml_eliza", "CA 125 (KU/mL) (Eliza)"),
        ("quantitation_results_for_crp", "Quantitation Results for CRP"),
        ("date_of_result_release_for_ca_125", "Date of Result Release for CA 125"),
        ("time_of_result_release_for_ca_125", "Time of Result Release for CA 125"),
        ("ca_72_4_uml_i", "CA 72-4 (U/mL) (I)"),
    ]

    for col_idx, (fieldname, label) in enumerate(individual_columns, start=1):
        cell = ws1.cell(row=1, column=col_idx, value=label)
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for row_idx, row in enumerate(doc.cancer_fluid_result, start=2):
        for col_idx, (fieldname, label) in enumerate(individual_columns, start=1):
            value = getattr(row, fieldname, None)
            factor = excel_factors.get(fieldname, 1)
            value = convert_excel_value(value, factor)
            if fieldname in two_decimal_fields:
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    pass

                # Source and Excel KU/ml
                pass
            
            cell = ws1.cell(
                row=row_idx,
                column=col_idx,
                value=value if value not in (None, "") else ""
            )
            
            if fieldname in two_decimal_fields:
                cell.number_format = "0.00"
            
            cell.font = body_font

    # ---- Sheet 2: Pool Result ----
    ws2 = wb.create_sheet("Pool Result")

    pool_columns = [
        ("pool_no", "Pool No"),
        ("date_of_sampling", "Date of Sampling"),
        ("sample_count", "Sample Count"),
        ("volume", "Volume"),
        ("bmf", "BMF"),
        ("registration_no", "Registration No"),
        ("date_of_result_release", "Date of Result Release"),
        ("time_of_result_release", "Time of Result Release"),
        ("qc_results", "QC Results"),
        ("marker", "Marker"),
        ("hbsag", "HBsAg"),
        ("hiv", "HIV"),
        ("hcv", "HCV"),
        ("ca_125", "CA 125 (KU/mL)"),
        ("cea", "CEA (mg/L)"),
        ("ca_72_4", "CA 72-4 (U/mL)"),
    ]

    for col_idx, (fieldname, label) in enumerate(pool_columns, start=1):
        cell = ws2.cell(row=1, column=col_idx, value=label)
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for row_idx, row in enumerate(doc.cf_pool_result, start=2):
        for col_idx, (fieldname, label) in enumerate(pool_columns, start=1):
            value = getattr(row, fieldname, None)
            factor = excel_factors.get(fieldname, 1)
            value = convert_excel_value(value, factor)
            if fieldname in two_decimal_fields:
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    pass

                # Source U/ml → Excel KU/ml
                pass
            
            cell = ws2.cell(
                row=row_idx,
                column=col_idx,
                value=value if value not in (None, "") else ""
            )
            

            if fieldname in two_decimal_fields:
                cell.number_format = "0.00"           
   
            cell.font = body_font

    # ---- Column widths, both sheets ----
    # ---- ID reporting and positive sample highlighting ----
    from openpyxl.styles import PatternFill
    from math import isfinite

    id_tests = {
        "hbsag": "HBSAGII",
        "hiv": "AHIV",
        "hcv": "A HCV2",
    }

    positive_fill = PatternFill(
        fill_type="solid",
        fgColor="FFC7CE"
    )

    positive_font = Font(
        name="Arial",
        bold=True,
        color="9C0006"
    )

    # Highlight positive ID results in Pool Result
    pool_id_cutoffs = {
        "hbsag": 50,
        "hiv": 100,
        "hcv": 100,
    }

    for row_idx, row in enumerate(doc.cf_pool_result, start=2):
        for fieldname, cutoff in pool_id_cutoffs.items():
            col_idx = next(
                i for i, (field, label)
                in enumerate(pool_columns, start=1)
                if field == fieldname
            )

            cell = ws2.cell(row=row_idx, column=col_idx)
            status = row.get(fieldname)
            positive = str(status or "").strip().lower() == "positive"

            if not positive:
                try:
                    positive = float(status) >= cutoff
                except (TypeError, ValueError):
                    positive = False

            if positive:
                cell.value = "Positive"
                cell.fill = positive_fill
                cell.font = positive_font

    # Map individual samples to their respective pools
    sample_pool_map = {}

    for pool in doc.pool_details:
        start = re.match(r"^(.*?)(\d+)$", pool.start_sample_id or "")
        end = re.match(r"^(.*?)(\d+)$", pool.end_sample_id or "")

        if not start or not end:
            frappe.throw("Invalid sample range in " + pool.pool_no)

        if start.group(1) != end.group(1):
            frappe.throw("Sample prefix mismatch in " + pool.pool_no)

        prefix = start.group(1)
        width = len(start.group(2))

        first = int(start.group(2))
        last = int(end.group(2))

        if first > last:
            frappe.throw("Invalid sample range in " + pool.pool_no)

        for number in range(first, last + 1):
            sample_id = prefix + str(number).zfill(width)

            if sample_id in sample_pool_map:
                frappe.throw("Overlapping pool range: " + sample_id)

            sample_pool_map[sample_id] = pool.pool_no

    # Use the complete pool summary, not only positive pools
    pool_lookup = {
        row.pool_no: row
        for row in doc.cf_pool_result
    }

    # Fetch submitted individual ID results in one query
    id_entries = frappe.get_all(
        "Test Result Entry",
        filters={
            "sample_registartion": doc.name,
            "docstatus": 1,
            "test_name": ["in", list(id_tests.values())]
        },
        fields=["sample_id", "test_name", "actual_value"]
    )

    individual_lookup = {}

    for entry in id_entries:
        key = (entry.sample_id, entry.test_name)

        if key in individual_lookup:
            frappe.throw(
                "Duplicate submitted ID result: "
                + str(key)
            )

        individual_lookup[key] = entry.actual_value

    # Update individual Excel reporting
    for row_idx, row in enumerate(
        doc.cancer_fluid_result, start=2
    ):
        sample_id = row.minipool_no
        pool_no = sample_pool_map.get(sample_id)
        pool_row = pool_lookup.get(pool_no)

        sample_positive = False

        for fieldname, test_name in id_tests.items():

            col_idx = next(
                i for i, (field, label)
                in enumerate(individual_columns, start=1)
                if field == fieldname
            )

            cell = ws1.cell(
                row=row_idx,
                column=col_idx
            )

            status = row.get(fieldname)
            key = (sample_id, test_name)

            if str(status or "").strip().lower() == "positive":

                raw_value = individual_lookup.get(key)

                try:
                    numeric_value = float(raw_value)

                    if not isfinite(numeric_value):
                        raise ValueError()

                except (TypeError, ValueError):
                    frappe.throw(
                        "Invalid positive ID value: "
                        + sample_id + " / " + test_name
                    )

                cell.value = "Positive"
                cell.fill = positive_fill
                cell.font = positive_font

                sample_positive = True

            elif status == "Negative" and key in individual_lookup:

                cell.value = "Negative"

            elif (
                status in ("NA", None, "")
                and key not in individual_lookup
                and pool_row
                and pool_row.get(fieldname) == "Negative"
            ):

                cell.value = "Negative"

            else:

                cell.value = "NA"

        # Highlight sample identifiers for positive samples
        if sample_positive:
            for col_idx in (1, 9):
                cell = ws1.cell(
                    row=row_idx,
                    column=col_idx
                )
                cell.fill = positive_fill
                cell.font = positive_font
    # FINAL_CEA_DISPLAY_FORMAT
    for ws in (ws1, ws2):
        for header_cell in ws[1]:
            if header_cell.value == "CEA (mg/L)":
                for row_number in range(2, ws.max_row + 1):
                    ws.cell(
                        row=row_number,
                        column=header_cell.column
                    ).number_format = "0.000"
    # END_FINAL_CEA_DISPLAY_FORMAT

    for ws in (ws1, ws2):
        for col_cells in ws.columns:
            max_len = max((len(str(c.value)) for c in col_cells if c.value), default=10)
            ws.column_dimensions[col_cells[0].column_letter].width = min(max_len + 2, 35)

    # ---- Save to a temp buffer, attach as a File, return the URL ----
    import io
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    file_name = f"Final_Result_{doc.name}.xlsx"
    file_doc = save_file(file_name, buffer.read(), doc.doctype, doc.name, is_private=0)

    return [True, "Excel file generated.", {"file_url": file_doc.file_url}]



#------------------------------------------------------------------#
#---------------------SAMPLE ID GENERATION CODE--------------------#
#------------------------------------------------------------------#
# Map sample_description → series code letter. Add more entries as new descriptions are introduced.
# sample_description_code_map = {
#     "Cancer Fluid": "C",
# }


#BUILD THE CURRENT SERIES PREFIX (e.g. "26C" or "JAN26C")
# def get_series_prefix(sample_description, posting_date=None, include_month=False):
#     date = frappe.utils.getdate(posting_date) if posting_date else frappe.utils.getdate(nowdate())
#     yy = str(date.year)[-2:]

#     code = sample_description_code_map.get(sample_description)
#     if not code:
#         frappe.throw(f"No series code configured for sample description: {sample_description}")

#     if include_month:
#         month_abbr = date.strftime("%b").upper()   # JAN, FEB, MAR...
#         return f"{month_abbr}{yy}{code}"

#     return f"{yy}{code}"


#FIND THE HIGHEST EXISTING SAMPLE NUMBER FOR THIS PREFIX, ACROSS BOTH MULTI-ENTRY (end_sample_id)
#AND SINGLE-ENTRY (sample_id) REGISTRATIONS, EXCLUDING THE CURRENT DOC (for edits)
# def get_next_sample_number(prefix, exclude_name=None):
#     pattern = f"{prefix}%"

#     end_filters = "end_sample_id LIKE %s"
#     single_filters = "sample_id LIKE %s"
#     end_params = [pattern]
#     single_params = [pattern]

#     if exclude_name:
#         end_filters += " AND name != %s"
#         single_filters += " AND name != %s"
#         end_params.append(exclude_name)
#         single_params.append(exclude_name)

#     max_end = frappe.db.sql(
#         f"""SELECT end_sample_id FROM `tabSample Registration`
#             WHERE {end_filters}
#             ORDER BY end_sample_id DESC LIMIT 1""",
#         tuple(end_params)
#     )
#     max_single = frappe.db.sql(
#         f"""SELECT sample_id FROM `tabSample Registration`
#             WHERE {single_filters}
#             ORDER BY sample_id DESC LIMIT 1""",
#         tuple(single_params)
#     )

#     candidates = []
#     if max_end:
#         candidates.append(max_end[0][0])
#     if max_single:
#         candidates.append(max_single[0][0])

#     if not candidates:
#         return 1

#     highest_num = 0
#     for sample_id in candidates:
#         match = re.match(rf"^{re.escape(prefix)}(\d+)$", sample_id.strip())
#         if match:
#             num = int(match.group(1))
#             if num > highest_num:
#                 highest_num = num

#     return highest_num + 1


#WHITELISTED ENDPOINT — JS CALLS THIS TO AUTO-POPULATE start_sample_id ON A NEW DOC
# @frappe.whitelist()
# def get_next_start_sample_id(sample_description, include_month=False, posting_date=None, width=5):
#     include_month = frappe.utils.cint(include_month)
#     width = frappe.utils.cint(width) or 5

#     prefix = get_series_prefix(sample_description, posting_date, bool(include_month))
#     next_number = get_next_sample_number(prefix)

#     return f"{prefix}{str(next_number).zfill(width)}"


#------------------------------------------------------------------#
#----------------------POOL NO GENERATION CODE---------------------#
#------------------------------------------------------------------#
#BUILD POOL NO FROM A ROW'S start_sample_id AND end_sample_id
# def build_pool_no(start_sample_id, end_sample_id):
#     def split_id(sample_id):
#         match = re.match(r"^(.*?)(\d+)$", sample_id.strip())
#         if not match:
#             frappe.throw(f"Invalid Sample ID format: {sample_id}")
#         prefix, num = match.groups()
#         return prefix, num   # keep num as the original zero-padded string

#     start_prefix, start_num = split_id(start_sample_id)
#     end_prefix, end_num = split_id(end_sample_id)

#     if start_prefix != end_prefix:
#         frappe.throw("Start and End Sample ID prefixes must match to build Pool No.")

#     return f"{start_prefix}/{start_num}-{end_num} Pool"

#POOL NO — CFPOOL1, CFPOOL2, ... Frappe keeps the last used number in its Series table,
#so every new pool continues from the previous one, across all registrations.
# def next_pool_no():
#     return make_autoname("CFPOOL.#")

#------------------------------------------------------------------#
#----------------------POOL NO GENERATION CODE---------------------#
#------------------------------------------------------------------#
def get_pool_series_prefix(posting_date=None):
    date = frappe.utils.getdate(posting_date) if posting_date else frappe.utils.getdate(nowdate())
    mm = date.strftime("%m")
    yy = date.strftime("%y")
    return f"{mm}{yy}P"


def next_pool_no(posting_date=None):
    prefix = get_pool_series_prefix(posting_date)
    return make_autoname(f"{prefix}.####")

#------------------------------------------------------------------#
#----------------------AUTO POOL CREATION CODE---------------------#
#------------------------------------------------------------------#
#BUILD POOL RANGES: pool_size VALID samples per pool, invalid samples skipped,
#LEFTOVER VALID SAMPLES BECOME THE LAST POOL. POOL BOUNDARIES ALWAYS LAND ON VALID SAMPLES.
#BUILD POOL RANGES: pool_size VALID samples per pool, invalid samples skipped.
#LEFTOVER SAMPLES: half a pool or less are added to the last pool, more than half become a new pool.
def generate_pool_ranges(start_sample_id, end_sample_id, pool_size, invalid_sample_ids=None):
    def split_id(sample_id):
        match = re.match(r"^(.*?)(\d+)$", str(sample_id).strip())
        if not match:
            frappe.throw(f"Invalid Sample ID format: {sample_id}")
        prefix, num = match.groups()
        return prefix, int(num), len(num)
 
    start_prefix, start_num, width = split_id(start_sample_id)
    end_prefix, end_num, _ = split_id(end_sample_id)
 
    if start_prefix != end_prefix:
        frappe.throw("Start and End Sample ID prefixes must match.")
    if start_num > end_num:
        frappe.throw("Start Sample ID cannot be greater than End Sample ID.")
 
    pool_size = frappe.utils.cint(pool_size)
    if pool_size < 1:
        frappe.throw("No. of samples in one pool must be at least 1.")
 
    # Invalid ids: ignore blanks, ignore anything with a different prefix or outside the range
    invalid_nums = set()
    for sample_id in (invalid_sample_ids or []):
        if not sample_id or not str(sample_id).strip():
            continue
        match = re.match(r"^(.*?)(\d+)$", str(sample_id).strip())
        if match and match.group(1) == start_prefix:
            invalid_nums.add(int(match.group(2)))
 
    valid_nums = [n for n in range(start_num, end_num + 1) if n not in invalid_nums]
 
    def fmt(num):
        return f"{start_prefix}{str(num).zfill(width)}"
 
    # pools = []
    # for i in range(0, len(valid_nums), pool_size):
    #     chunk = valid_nums[i:i + pool_size]
    #     pools.append({
    #         "start_sample_id": fmt(chunk[0]),
    #         "end_sample_id": fmt(chunk[-1]),
    #         # "pool_no": build_pool_no(fmt(chunk[0]), fmt(chunk[-1])),
    #         "total_samples": len(chunk),   # VALID samples only (invalid ones are excluded)
    #     })
 
    # return pools
    chunks = [valid_nums[i:i + pool_size] for i in range(0, len(valid_nums), pool_size)]

    # If the leftover samples are half a pool or less, add them to the last full pool
    # instead of making a very small pool of their own.
    if len(chunks) > 1 and len(chunks[-1]) * 2 <= pool_size:
        chunks[-2].extend(chunks.pop())

    pools = []
    for chunk in chunks:
        pools.append({
            "start_sample_id": fmt(chunk[0]),
            "end_sample_id": fmt(chunk[-1]),
            # "pool_no": build_pool_no(fmt(chunk[0]), fmt(chunk[-1])),
            "total_samples": len(chunk),   # VALID samples only (invalid ones are excluded)
        })

    return pools
 
 
#WHITELISTED ENDPOINT — CLIENT SCRIPT CALLS THIS SO IT CAN SHOW THE "Pool Are Getting Created" FREEZE MESSAGE
# @frappe.whitelist()
# def generate_pool_details(start_sample_id, end_sample_id, no_of_samples_in_one_pool, invalid_sample_ids=None):
#     if isinstance(invalid_sample_ids, str):
#         invalid_sample_ids = frappe.parse_json(invalid_sample_ids)

#     pools = generate_pool_ranges(
#         start_sample_id,
#         end_sample_id,
#         no_of_samples_in_one_pool,
#         invalid_sample_ids or []
#     )

#     # PREVIEW ONLY: show the numbers the pools will get. The counter is only read here, not used up.
#     # last_used = frappe.utils.cint(frappe.db.get_value("Series", "CFPOOL", "current"))
#     last_used = frappe.utils.cint(
#         frappe.db.sql(
#             "SELECT current FROM `tabSeries` WHERE name = %s",
#             ("CFPOOL",)
#         )[0][0]
#     ) if frappe.db.exists("Series", "CFPOOL") else 0
#     for i, pool in enumerate(pools, start=1):
#         pool["pool_no"] = f"CFPOOL{last_used + i}"

#     return pools

#WHITELISTED ENDPOINT — CLIENT SCRIPT CALLS THIS SO IT CAN SHOW THE "Pool Are Getting Created" FREEZE MESSAGE
@frappe.whitelist()
def generate_pool_details(start_sample_id, end_sample_id, no_of_samples_in_one_pool, invalid_sample_ids=None, posting_date=None):
    if isinstance(invalid_sample_ids, str):
        invalid_sample_ids = frappe.parse_json(invalid_sample_ids)

    pools = generate_pool_ranges(
        start_sample_id,
        end_sample_id,
        no_of_samples_in_one_pool,
        invalid_sample_ids or []
    )

    # PREVIEW ONLY: show the numbers the pools will get. The counter is only read here, not used up.
    prefix = get_pool_series_prefix(posting_date)
    last_used = frappe.utils.cint(
        frappe.db.sql(
            "SELECT current FROM `tabSeries` WHERE name = %s",
            (prefix,)
        )[0][0]
    ) if frappe.db.exists("Series", prefix) else 0

    for i, pool in enumerate(pools, start=1):
        pool["pool_no"] = f"{prefix}{str(last_used + i).zfill(4)}"

    return pools

# @frappe.whitelist()
# def generate_pool_details(start_sample_id, end_sample_id, no_of_samples_in_one_pool, invalid_sample_ids=None):
#     if isinstance(invalid_sample_ids, str):
#         invalid_sample_ids = frappe.parse_json(invalid_sample_ids)
 
#     return generate_pool_ranges(
#         start_sample_id,
#         end_sample_id,
#         no_of_samples_in_one_pool,
#         invalid_sample_ids or []
#     )



class SampleRegistration(Document):

    def autoname(self):
        self.name = make_autoname(".#####")
    

    def before_validate(self):
        if (
            self.is_new()
            and self.sample_description == "Cancer Fluid"
            and self.registration_type == "Multiple Entry"
            and self.start_sample_id
            and self.end_sample_id
            and frappe.utils.cint(self.get("no_of_samples_in_one_pool")) > 0
        ):
            invalid_ids = [
                row.sample_id
                for row in (self.get("invalid_sample_table") or [])
                if row.sample_id
            ]
 
            self.set("pool_details", [])
 
            # for pool in generate_pool_ranges(
            #     self.start_sample_id,
            #     self.end_sample_id,
            #     self.no_of_samples_in_one_pool,
            #     invalid_ids
            # ):
            #     self.append("pool_details", pool)

            for pool in generate_pool_ranges(
                self.start_sample_id,
                self.end_sample_id,
                self.no_of_samples_in_one_pool,
                invalid_ids
            ):
                pool["pool_no"] = next_pool_no()
                self.append("pool_details", pool)
    

    def validate(self):
        if self.sample_description == "Cancer Fluid":
            # if self.registration_type == "Multiple Entry" and self.start_sample_id and self.end_sample_id:
            #     self.validate_sample_id_series()
            # elif self.registration_type == "Single Entry" and self.sample_id:
            #     self.validate_single_sample_id_series()
            
            self.validate_and_set_pool_nos()

    def validate_and_set_pool_nos(self):
        for row in self.pool_details:
            if row.start_sample_id and row.end_sample_id and not row.pool_no:
                row.pool_no = next_pool_no()
                
    # def validate_and_set_pool_nos(self):
    #     for row in self.pool_details:
    #         if row.start_sample_id and row.end_sample_id:
    #             row.pool_no = build_pool_no(row.start_sample_id, row.end_sample_id)   # ✅ always recompute, don't trust manual input

    # def validate_sample_id_series(self):
    #     def split_id(sample_id):
    #         match = re.match(r"^(.*?)(\d+)$", sample_id.strip())
    #         if not match:
    #             frappe.throw(f"Invalid Sample ID format: {sample_id}")
    #         prefix, num = match.groups()
    #         return prefix, int(num), len(match.group(2))

    #     start_prefix, start_num, start_width = split_id(self.start_sample_id)
    #     end_prefix, end_num, _ = split_id(self.end_sample_id)

    #     if start_prefix != end_prefix:
    #         frappe.throw("Start and End Sample ID prefixes must match.")
    #     if start_num > end_num:
    #         frappe.throw("Start Sample ID cannot be greater than End Sample ID.")

    #     # ✅ confirm the prefix actually belongs to the current series
    #     include_month = True   # flip to True if you adopt the month-inclusive format
    #     expected_prefix = get_series_prefix(self.sample_description, self.get("posting_date"), include_month)

    #     if start_prefix != expected_prefix:
    #         frappe.throw(
    #             f"Sample ID prefix '{start_prefix}' does not match the current series prefix "
    #             f"'{expected_prefix}'. Please check the Sample Description and dates."
    #         )

    #     # ✅ confirm this range picks up where the ongoing series actually left off
    #     next_expected_number = get_next_sample_number(expected_prefix, exclude_name=self.name)
    #     if start_num < next_expected_number:
    #         frappe.throw(
    #             f"Start Sample ID is behind the current ongoing series. "
    #             f"The next expected number is {expected_prefix}{str(next_expected_number).zfill(start_width)}."
    #         )
    
    # def validate_single_sample_id_series(self):
    #     def split_id(sample_id):
    #         match = re.match(r"^(.*?)(\d+)$", sample_id.strip())
    #         if not match:
    #             frappe.throw(f"Invalid Sample ID format: {sample_id}")
    #         prefix, num = match.groups()
    #         return prefix, int(num), len(match.group(2))

    #     prefix, num, width = split_id(self.sample_id)

    #     include_month = False   # flip to True if you adopt the month-inclusive format
    #     expected_prefix = get_series_prefix(self.sample_description, self.get("posting_date"), include_month)

    #     if prefix != expected_prefix:
    #         frappe.throw(
    #             f"Sample ID prefix '{prefix}' does not match the current series prefix "
    #             f"'{expected_prefix}'. Please check the Sample Description and dates."
    #         )

    #     next_expected_number = get_next_sample_number(expected_prefix, exclude_name=self.name)
    #     if num < next_expected_number:
    #         frappe.throw(
    #             f"Sample ID is behind the current ongoing series. "
    #             f"The next expected number is {expected_prefix}{str(next_expected_number).zfill(width)}."
    #         )


    def on_update(self):
        if (
            self.get(READY_TO_TEST_FIELD)
            and self.has_value_changed(READY_TO_TEST_FIELD)
            and not self.flags.creating_test_entries
        ):
            self.flags.creating_test_entries = True
            try:
                self.create_test_result_entries()

                if (
                    self.registration_type == "Multiple Entry"
                    and self.sample_description == "Cancer Fluid"
                    and self.count
                    and self.pool_entry_count
                    and not self.get("custom_screening_state")
                ):
                    import json

                    state = json.dumps({
                        "version": 1,
                        "completed": {}
                    })

                    frappe.db.set_value(
                        "Sample Registration",
                        self.name,
                        "custom_screening_state",
                        state,
                        update_modified=False
                    )

                    self.custom_screening_state = state

            finally:
                self.flags.creating_test_entries = False
    
    #HIDE SUBMIT BUTTON
    # def before_submit(self):
    #     if self.waiting_status != "Completed":
    #         frappe.throw("This registration can only be submitted after Waiting Status is set to Completed.")
 
    #ONCE TICKED, IT CANNOT BE UNTICKED — entries already exist and unticking/re-ticking would try to create them again
    def before_save(self):
        before = self.get_doc_before_save()

        # Screening state is maintained exclusively by the backend.
        if self.is_new():
            self.custom_screening_state = None
        else:
            self.custom_screening_state = frappe.db.get_value(
                "Sample Registration",
                self.name,
                "custom_screening_state",
                for_update=True
            )

        if before and before.get(READY_TO_TEST_FIELD) and not self.get(READY_TO_TEST_FIELD):
            frappe.throw("Ready to test cannot be unchecked once test entries have been created.")


    # def after_insert(self):
    def create_test_result_entries(self):
        if self.registration_type == "Multiple Entry" and self.sample_description == "Cancer Fluid":
            if self.start_sample_id and self.end_sample_id and len(self.pool_details) > 0:
                # Regex to split prefix + number
                def split_id(sample_id):
                    match = re.match(r"^(.*?)(\d+)$", sample_id.strip())
                    if not match:
                        frappe.throw(f"Invalid Sample ID format: {sample_id}")
                    prefix, num = match.groups()
                    return prefix, int(num), len(match.group(2))  # width for padding

                start_prefix, start_num, width = split_id(self.start_sample_id)
                end_prefix, end_num, _ = split_id(self.end_sample_id)

                if start_prefix != end_prefix:
                    frappe.throw("Start and End Sample ID prefixes must match.")

                if start_num > end_num:
                    frappe.throw("Start Sample ID cannot be greater than End Sample ID.")

                # Generate all sample IDs in range
                sample_ids = [
                    f"{start_prefix}{str(i).zfill(width)}"
                    for i in range(start_num, end_num + 1)
                ]

                invalid_keys = get_invalid_sample_keys(self)
                sample_ids = [s for s in sample_ids if _sample_key(s) not in invalid_keys]

                #Multiple Entry Individual Sample ID Entry
                for row in self.test_profile:
                    profile_doc = frappe.get_doc("Profile Master", row.profile)
                    
                    #individual sample test table
                    for row in profile_doc.individual_sample_tests:
                        if row.test_name == "CA15-3 2":
                            for sample_id in sample_ids:
                                exists = frappe.db.exists(
                                    "Test Result Entry",
                                    {
                                        "sample_registartion": self.name,
                                        "sample_id": sample_id,
                                        "test_name": row.test_name
                                    }
                                )
                                if not exists:
                                    new_entry = frappe.get_doc({
                                        "doctype": "Test Result Entry",
                                        "sample_registartion": self.name,
                                        "sample_id": sample_id,
                                        "test_name": row.test_name,
                                        "volume_after_qc": self.volume_after_qc
                                    })
                                    new_entry.insert(ignore_permissions=True)
                    
                    #pool sample test table
                    if profile_doc.is_pool_applicable == 1:
                        for testrow in profile_doc.pool_sample_tests:
                            for pool in self.pool_details:
                                if testrow.test_name in ["CEA Pool", "CA125 Pool"]:
                                    exists = frappe.db.exists(
                                        "Test Result Entry",
                                        {
                                            "sample_registartion": self.name,
                                            "pool_no": pool.pool_no,
                                            "test_name": testrow.test_name
                                        }
                                    )
                                    if not exists:
                                        new_entry = frappe.get_doc({
                                            "doctype": "Test Result Entry",
                                            "sample_registartion": self.name,
                                            "pool_no": pool.pool_no,
                                            # "dilution": "100 DIL",
                                            "dilution": get_test_dilution(self, testrow.test_name, "100 DIL"),
                                            "test_name": testrow.test_name,
                                            "volume_after_qc": self.volume_after_qc
                                        })
                                        new_entry.insert(ignore_permissions=True)

                                if testrow.test_name in ["CA72-4 Pool", "HBSAGII Pool", "AHIV Pool", "A HCV2 Pool"]:
                                    exists = frappe.db.exists(
                                        "Test Result Entry",
                                        {
                                            "sample_registartion": self.name,
                                            "pool_no": pool.pool_no,
                                            "test_name": testrow.test_name
                                        }
                                    )
                                    if not exists:
                                        new_entry = frappe.get_doc({
                                            "doctype": "Test Result Entry",
                                            "sample_registartion": self.name,
                                            "pool_no": pool.pool_no,
                                            # "dilution": "10 DIL",
                                            "dilution": get_test_dilution(self, testrow.test_name, "10 DIL"),
                                            "test_name": testrow.test_name,
                                            "volume_after_qc": self.volume_after_qc
                                        })
                                        new_entry.insert(ignore_permissions=True)
                        self.pool_entry_count = len(self.pool_details) * 6
                        # self.save()
                        safe_save(self, ignore_permissions=True)
