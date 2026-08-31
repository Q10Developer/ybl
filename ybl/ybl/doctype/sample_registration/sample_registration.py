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

# Map condition strings to safe Python operators
ops = {
    "<=": operator.le,
    ">=": operator.ge,
    "<": operator.lt,
    ">": operator.gt,
    "==": operator.eq,
}

test_table_map = {
    "CA 15-3 Activity- Roche": "ca_15_3_result",
    "CA 19-9 Activity- Roche": "ca_19_9_test_result",
    "CA 72-4 Activity- Roche": "ca_72_4_and_id_result",
    "HBsAg Roche": "ca_72_4_and_id_result",
    "HIV Roche": "hiv_result",
    "AHCV Roche": "hcv_result",
}

id_individual_tests = {
    "HBsAg Roche Pool": "HBsAg Roche",
    "HIV Roche Pool": "HIV Roche",
    "AHCV Roche Pool": "AHCV Roche",
    "CA 72-4 Activity- Roche Pool": "CA 72-4 Activity- Roche"
}

def safe_save(doc, **kwargs):
    """Save doc, retrying once with a reload if another process modified it in the meantime."""
    for attempt in range(3):
        try:
            doc.save(**kwargs)
            return doc
        except frappe.TimestampMismatchError:
            doc.reload()
    doc.save(**kwargs)
    return doc

#INDIVIDUAL SAMPLE ID TESTS
@frappe.whitelist()
def fetch_and_append_results(name, test):
    frappe.db.sql("SELECT name FROM `tabSample Registration` WHERE name=%s FOR UPDATE", (name,))
    doc = frappe.get_doc("Sample Registration", name)

    # Field selection varies for CA 19-9
    fields = ["name", "sample_id", "test_name", "actual_value", "docstatus", "dilution"]
    if test == "CA 19-9 Activity- Roche":
        fields.append("cross_percent")

    records = frappe.get_all(
        "Test Result Entry",
        filters={"sample_registartion": doc.name, "test_name": test},
        fields=fields
    )

    if not records:
        return [False, "No records found."]

    cutoff_value, condition = frappe.db.get_value(
        "Test Master", {"name": test}, ["cutoff", "condition"]
    )
    if not cutoff_value or not condition:
        return [False, "Cutoff or condition not defined in Test Master"]

    # Completeness check
    if test == "CA 19-9 Activity- Roche":
        incomplete = [r for r in records if not r.cross_percent or r.docstatus != 1]
    else:
        incomplete = [r for r in records if not r.actual_value or r.docstatus != 1]

    if incomplete:
        return [False, "This test is currently in process and results are not yet submitted."]

    test_table = test_table_map.get(test)
    if not test_table:
        return [False, f"No child table mapping defined for {test}"]

    # Append logic
    hbsag_appended = False
    hcv_created = 0
    ca19_9_appended_sample_ids = set()
    hbsag_appended_sample_ids = set()
    table_was_empty = not getattr(doc, test_table)
    hbsag_out_of_cutoff_sample_ids = set()

    for r in records:
        if test in ["CA 72-4 Activity- Roche", "HBsAg Roche"]:
            # ✅ only take entries from this stage, not the earlier pool-stage ones (dilution="10 DIL")
            if r.dilution:
                continue
            
            # ✅ no cutoff check for these two — just append if not already present
            already_exists = any(row.test_result_entry == r.name for row in getattr(doc, test_table))
            if already_exists:
                continue
            child = doc.append(test_table, {})
            child.test_result_entry = r.name
            if test == "HBsAg Roche":
                hbsag_appended = True
                if r.sample_id:
                    hbsag_appended_sample_ids.add(r.sample_id)
                    # ✅ only mark for HIV creation if actual_value is genuinely out of cutoff
                    if r.actual_value and ops[condition](float(r.actual_value), float(cutoff_value)):
                        hbsag_out_of_cutoff_sample_ids.add(r.sample_id)
        else:
            # cutoff check still applies here — CA 19-9, HIV, HCV
            value = float(r.cross_percent) if test == "CA 19-9 Activity- Roche" else float(r.actual_value)
            if ops[condition](value, float(cutoff_value)):
                if table_was_empty:
                    already_exists = any(row.test_result_entry == r.name for row in getattr(doc, test_table))
                    if already_exists:
                        continue
                    child = doc.append(test_table, {})
                    child.test_result_entry = r.name
                    if test == "CA 19-9 Activity- Roche":
                        ca19_9_appended_sample_ids.add(r.sample_id)
                    if test in ["HIV Roche", "HCV Roche"]:
                        result = make_next_test_entry(doc, test)
                        if test == "HIV Roche":
                            doc.hcv_count = (doc.hcv_count or 0) + result

    # Next test entry logic
    if test == "CA 19-9 Activity- Roche":
        ca_72_4_created, hbsag_created = make_next_test_entry(doc, test, sample_ids=ca19_9_appended_sample_ids)
        doc.ca_72_4_and_id_count = (doc.ca_72_4_and_id_count or 0) + ca_72_4_created
        doc.hbsag_count = (doc.hbsag_count or 0) + hbsag_created

    if test == "HBsAg Roche" and hbsag_appended:
        # hiv_created = make_next_test_entry(doc, "HBsAg Roche", sample_ids=hbsag_appended_sample_ids)
        hiv_created = make_next_test_entry(doc, "HBsAg Roche", sample_ids=hbsag_out_of_cutoff_sample_ids)   # ✅ not hbsag_appended_sample_ids
        doc.hiv_count = (doc.hiv_count or 0) + hiv_created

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
#     if test == "CA 19-9 Activity- Roche":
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
#     if test == "CA 19-9 Activity- Roche":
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
#     if test in ["CA 72-4 Activity- Roche", "HBsAg Roche"]:
#         # ✅ no cutoff check for these two — just append if not already present
#         already_exists = any(row.test_result_entry == r.name for row in getattr(doc, test_table))
#         if already_exists:
#             continue
#         child = doc.append(test_table, {})
#         child.test_result_entry = r.name
#         if test == "HBsAg Roche":
#             hbsag_appended = True
#             if r.sample_id:
#                 hbsag_appended_sample_ids.add(r.sample_id)
#     else:
#         # cutoff check still applies here — CA 19-9, HIV, HCV
#         value = float(r.cross_percent) if test == "CA 19-9 Activity- Roche" else float(r.actual_value)
#         if ops[condition](value, float(cutoff_value)):
#             if table_was_empty:
#                 already_exists = any(row.test_result_entry == r.name for row in getattr(doc, test_table))
#                 if already_exists:
#                     continue
#                 child = doc.append(test_table, {})
#                 child.test_result_entry = r.name
#                 if test == "CA 19-9 Activity- Roche":
#                     ca19_9_appended_sample_ids.add(r.sample_id)
#                 if test in ["HIV Roche", "HCV Roche"]:
#                     result = make_next_test_entry(doc, test)
#                     if test == "HIV Roche":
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
    #     value = float(r.cross_percent) if test == "CA 19-9 Activity- Roche" else float(r.actual_value)
    #     if ops[condition](value, float(cutoff_value)):
    #         if test in ["CA 72-4 Activity- Roche", "HBsAg Roche"]:
    #             # Always check duplicates, regardless of table emptiness
    #             already_exists = any(row.test_result_entry == r.name for row in getattr(doc, test_table))
    #             if already_exists:
    #                 continue
    #             child = doc.append(test_table, {})
    #             child.test_result_entry = r.name
    #             if test == "HBsAg Roche":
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
    #                 if test == "CA 19-9 Activity- Roche":
    #                     ca19_9_appended_sample_ids.add(r.sample_id)
    #                 if test in ["HIV Roche", "HCV Roche"]:
    #                     # make_next_test_entry(doc, test)
    #                     result = make_next_test_entry(doc, test)
    #                     if test == "HIV Roche":
    #                         doc.hcv_count = (doc.hcv_count or 0) + result
    
    # doc.flags.ignore_version = True
    # doc.save()

    # Next test entry logic
    # if test == "CA 19-9 Activity- Roche":
    #     # make_next_test_entry(doc, test)
    #     ca_72_4_created, hbsag_created = make_next_test_entry(doc, test, sample_ids=ca19_9_appended_sample_ids)   # ✅ not just make_next_test_entry(doc, test)
    #     doc.ca_72_4_and_id_count = (doc.ca_72_4_and_id_count or 0) + ca_72_4_created
    #     doc.hbsag_count = (doc.hbsag_count or 0) + hbsag_created
    
    # if test == "HBsAg Roche" and hbsag_appended:
    #     # make_next_test_entry(doc, "HBsAg Roche")
    #     hiv_created = make_next_test_entry(doc, "HBsAg Roche", sample_ids=hbsag_appended_sample_ids)   # ✅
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

    records = frappe.get_all(
        "Test Result Entry",
        filters={"sample_registartion": doc.name, "pool_no": ["!=", ""]},
        fields=["name", "sample_id", "pool_no", "test_name", "actual_value", "docstatus"]
    )
    if not records:
        return [False, "No records found."]

    # Group records by pool_no
    pools = {}
    for rec in records:
        if rec.docstatus != 1 or not rec.actual_value:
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
                if ops[condition](float(rec.actual_value), float(cutoff_value)):
                    out_of_range = True
                    break  # ✅ stop checking further tests

        # Append only if at least one test failed
        if out_of_range:
            poolchild = doc.append("pool_result", {})
            poolchild.pool_no = pool_no
            poolchild.start_sample_id = reg_row.start_sample_id
            poolchild.end_sample_id = reg_row.end_sample_id
            # assign all six test values
            poolchild.cea_activity_roche = test_values.get("CEA Activity- Roche")
            poolchild.ca_125_activity_roche = test_values.get("CA 125 Activity- Roche")
            poolchild.ca_72_4_activity_roche = test_values.get("CA 72-4 Activity- Roche Pool")
            poolchild.hbsag_roche_pool = test_values.get("HBsAg Roche Pool")
            poolchild.hiv_roche_pool = test_values.get("HIV Roche Pool")
            poolchild.ahcv_roche_pool = test_values.get("AHCV Roche Pool")

    # doc.reload()

    # doc.flags.ignore_version = True
    # doc.save(ignore_permissions=True)
    count = make_sample_test_entry(doc)
    # doc.pool_sample_count=count
    doc.pool_sample_count = (doc.pool_sample_count or 0) + count
    safe_save(doc, ignore_permissions=True)
    
    return [True, "Pool results appended successfully.", {"type": "pool"}]



#SAMPLE TEST ENTRY OF INDIVIDUAL POOL SAMPLES
@frappe.whitelist()
def fetch_and_append_individual_pool_results(name):
    frappe.db.sql("SELECT name FROM `tabSample Registration` WHERE name=%s FOR UPDATE", (name,))   # ✅ add this line
    doc = frappe.get_doc("Sample Registration", name)

    records = frappe.get_all(
        "Test Result Entry",
        filters={
            "sample_registartion": doc.name,
            "dilution": ["!=", ""],
            "sample_id": ["!=", ""]
        },
        fields=["name", "sample_id", "test_name", "actual_value", "docstatus"]
    )
    if not records:
        return [False, "No records found."]

    # Check completeness
    incomplete = [rec for rec in records if not rec.actual_value or rec.docstatus != 1]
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
                    if ops[condition](float(rec.actual_value), float(cutoff_value)):
                        out_of_range = True
                test_values[rec.test_name] = rec.actual_value

            # Append only if at least one test is out of cutoff
            if out_of_range:
                poolchild = doc.append("pool_sample_result", {})
                poolchild.sample_id = sample_id
                poolchild.cea_activity_roche = test_values.get("CEA Activity- Roche") or "NA"
                poolchild.ca_125_activity_roche = test_values.get("CA 125 Activity- Roche") or "NA"
                poolchild.ca_72_4_activity_roche = test_values.get("CA 72-4 Activity- Roche") or "NA"
                poolchild.hbsag_roche = test_values.get("HBsAg Roche") or "NA"
                poolchild.hiv_roche = test_values.get("HIV Roche") or "NA"
                poolchild.ahcv_roche = test_values.get("AHCV Roche") or "NA"

        doc.flags.ignore_version = True
        # doc.save(ignore_permissions=True)
        created_count = make_next_test_entry(doc, "CA 15-3 Activity- Roche")
        doc.ca_19_9_count = (doc.ca_19_9_count or 0) + created_count
        safe_save(doc, ignore_permissions=True)
    # make_next_test_entry(doc, "CA 15-3 Activity- Roche")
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

        test_map = {
            "cea_activity_roche": "CEA Activity- Roche",
            "ca_125_activity_roche": "CA 125 Activity- Roche",
            "ca_72_4_activity_roche": "CA 72-4 Activity- Roche Pool",
            "hbsag_roche_pool": "HBsAg Roche Pool",
            "hiv_roche_pool": "HIV Roche Pool",
            "ahcv_roche_pool": "AHCV Roche Pool"
        }

        for fieldname, pool_test_name in test_map.items():
            value = getattr(pool, fieldname, None)
            if not value:
                continue

            cutoff_value, condition = frappe.db.get_value("Test Master", {"name": pool_test_name}, ["cutoff", "condition"])
            if not cutoff_value or not condition:
                continue

            if ops[condition](float(value), float(cutoff_value)):
                # Use consistent actual test name
                if pool_test_name in ["HBsAg Roche Pool", "HIV Roche Pool", "AHCV Roche Pool", "CA 72-4 Activity- Roche Pool"]:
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
                            "dilution": "10 DIL",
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
                if current_test_name == "CA 15-3 Activity- Roche":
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
                elif current_test_name == "CA 19-9 Activity- Roche":

                    if idx + 1 < len(child_table):
                        next_tests = child_table[idx + 1: idx + 3]

                        # ✅ Deduplicate sample IDs
                        # sample_ids = {row.sample_id for row in doc.ca_19_9_test_result if row.sample_id}
                        if sample_ids is None:   # ✅ fallback for any other caller
                            sample_ids = {row.sample_id for row in doc.ca_19_9_test_result if row.sample_id}

                        for test in next_tests:
                            for sample_id in sample_ids:
                                if test.test_name == "HBsAg Roche":
                                    if not frappe.db.exists("Test Result Entry", {
                                        "sample_registartion": doc.name,
                                        "sample_id": sample_id,
                                        "test_name": test.test_name,
                                        "dilution": "10 DIL"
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

                # HBsAg Roche → create next row
                elif current_test_name == "HBsAg Roche":
                    if idx + 1 < len(child_table):
                        next_row = child_table[idx + 1]
                        hbsag_cutoff_value, hbsag_condition = frappe.db.get_value(
                            "Test Master", {"name": "HBsAg Roche"}, ["cutoff", "condition"]
                        )

                        # ✅ from previous runs — only keep sample_ids whose actual_value was out of cutoff
                        saved_hbsag_sample_ids = set()
                        if hbsag_cutoff_value and hbsag_condition:
                            for row in doc.ca_72_4_and_id_result:
                                if row.test_name == "HBsAg Roche" and row.sample_id and row.test_result_entry:
                                    actual_value = frappe.db.get_value("Test Result Entry", row.test_result_entry, "actual_value")
                                    if actual_value and ops[hbsag_condition](float(actual_value), float(hbsag_cutoff_value)):
                                        saved_hbsag_sample_ids.add(row.sample_id)

                        hbsag_sample_ids = saved_hbsag_sample_ids | (sample_ids or set())
                        # ✅ sample_ids already saved and fetched from previous runs
                        # saved_hbsag_sample_ids = {
                        #     row.sample_id for row in doc.ca_72_4_and_id_result
                        #     if row.test_name == "HBsAg Roche" and row.sample_id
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

                # HIV Roche → create next row
                elif current_test_name == "HIV Roche":
                    if idx + 1 < len(child_table):
                        next_row = child_table[idx + 1]
                        for sample in doc.hiv_result:
                            if not frappe.db.exists("Test Result Entry", {
                                "sample_registartion": doc.name,
                                "sample_id": sample.sample_id,
                                "test_name": next_row.test_name,
                                "dilution": ""
                            }):
                                new_entry = frappe.get_doc({
                                    "doctype": "Test Result Entry",
                                    "sample_registartion": doc.name,
                                    "sample_id": sample.sample_id,
                                    "test_name": next_row.test_name,
                                    "volume_after_qc": doc.volume_after_qc
                                })
                                new_entry.insert(ignore_permissions=True)
                                hcv_created += 1
    # Get latest version before updating counters
    # doc.reload()
    # ✅ Update counts after all inserts
    if current_test_name == "CA 15-3 Activity- Roche":
        # doc.ca_19_9_count = (doc.ca_19_9_count or 0) + created_count
        return created_count
    elif current_test_name == "CA 19-9 Activity- Roche":
        # doc.ca_72_4_and_id_count = (doc.ca_72_4_and_id_count or 0) + ca_72_4_created
        # doc.hbsag_count = (doc.hbsag_count or 0) + hbsag_created
        return ca_72_4_created, hbsag_created
    elif current_test_name == "HBsAg Roche":
        # doc.hiv_count = (doc.hiv_count or 0) + hiv_created
        return hiv_created
    elif current_test_name == "HIV Roche":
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
def get_actual_value(doc, test_name, sample_id=None, pool_no=None, dilution_present=None):
    filters = {"sample_registartion": doc.name, "test_name": test_name}
    if sample_id is not None:
        filters["sample_id"] = sample_id
    if pool_no is not None:
        filters["pool_no"] = pool_no
    if dilution_present is True:
        filters["dilution"] = ["!=", ""]
    elif dilution_present is False:
        filters["dilution"] = ["in", ["", None]]
    return frappe.db.get_value("Test Result Entry", filters, "actual_value")

#PER-TEST RESULT (INDIVIDUAL) — returns Positive / Negative / NA for one test
def get_individual_test_result(doc, sample_id, test_name):
    entry = frappe.db.get_value(
        "Test Result Entry",
        {"sample_registartion": doc.name, "sample_id": sample_id, "test_name": test_name},
        "actual_value"
    )
    if not entry:
        return "NA"

    cutoff_value, condition = frappe.db.get_value("Test Master", {"name": test_name}, ["cutoff", "condition"])
    if not cutoff_value or not condition:
        return "NA"

    if ops[condition](float(entry), float(cutoff_value)):
        return "Positive"   # ✅ out of cutoff → Positive now
    return "Negative"


#PER-TEST RESULT (POOL) — returns Positive / Negative / NA for one test
def get_pool_test_result(doc, pool_no, test_name):
    entry = frappe.db.get_value(
        "Test Result Entry",
        {"sample_registartion": doc.name, "pool_no": pool_no, "test_name": test_name},
        "actual_value"
    )
    if not entry:
        return "NA"

    cutoff_value, condition = frappe.db.get_value("Test Master", {"name": test_name}, ["cutoff", "condition"])
    if not cutoff_value or not condition:
        return "NA"

    if ops[condition](float(entry), float(cutoff_value)):
        return "Positive"
    return "Negative"

# #ID TESTING RESULT (INDIVIDUAL) — HBsAg / HIV / AHCV
# def get_individual_id_testing(doc, sample_id):
#     id_tests = ["HBsAg Roche", "HIV Roche", "AHCV Roche"]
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
#             if ops[condition](float(e.actual_value), float(cutoff_value)):
#                 return "Positive"
#     return "Negative"


# #ID TESTING RESULT (POOL) — HBsAg Pool / HIV Pool / AHCV Pool
# def get_pool_id_testing(doc, pool_no):
#     id_tests = ["HBsAg Roche Pool", "HIV Roche Pool", "AHCV Roche Pool"]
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
#             if ops[condition](float(e.actual_value), float(cutoff_value)):
#                 return "Positive"
#     return "Negative"


#BUILD INDIVIDUAL SAMPLE RESULT TABLE — cancer_fluid_result
def build_cancer_fluid_result(doc):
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

        row.hbsag = get_individual_test_result(doc, sample_id, "HBsAg Roche")
        row.hiv = get_individual_test_result(doc, sample_id, "HIV Roche")
        row.hcv = get_individual_test_result(doc, sample_id, "AHCV Roche")

        ca_15_3_value = get_actual_value(doc, "CA 15-3 Activity- Roche", sample_id=sample_id)
        row.ca_15_3_uml = ca_15_3_value if ca_15_3_value else "NA"

        ca_19_9_entry = frappe.db.get_value(
            "Test Result Entry",
            {"sample_registartion": doc.name, "sample_id": sample_id, "test_name": "CA 19-9 Activity- Roche"},
            ["actual_value", "cross_percent"], as_dict=True
        )
        row.ca_19_9_uml = ca_19_9_entry.actual_value if ca_19_9_entry and ca_19_9_entry.actual_value else "NA"
        row._contamination_wrt_ca_15_3 = ca_19_9_entry.cross_percent if ca_19_9_entry and ca_19_9_entry.cross_percent else "NA"

        ca_125_value = get_actual_value(doc, "CA 125 Activity- Roche", sample_id=sample_id, dilution_present=True)
        row.ca_125_kuml = ca_125_value if ca_125_value else "NA"

        cea_value = get_actual_value(doc, "CEA Activity- Roche", sample_id=sample_id, dilution_present=True)
        row.cea_mgl = cea_value if cea_value else "NA"

        ca_72_4_pool_stage = get_actual_value(doc, "CA 72-4 Activity- Roche", sample_id=sample_id, dilution_present=True)
        row.ca_72_4_uml = ca_72_4_pool_stage if ca_72_4_pool_stage else "NA"

        row.ca_125_kuml_eliza = ""
        row.quantitation_results_for_crp = ""
        row.date_of_result_release_for_ca_125 = ""
        row.time_of_result_release_for_ca_125 = ""

        ca_72_4_next_stage = get_actual_value(doc, "CA 72-4 Activity- Roche", sample_id=sample_id, dilution_present=False)
        row.ca_72_4_uml_i = ca_72_4_next_stage if ca_72_4_next_stage else "NA"

    return doc


#BUILD POOL RESULT TABLE — cf_pool_result
def build_cf_pool_result(doc):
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
        row.hbsag = get_pool_test_result(doc, pool_no, "HBsAg Roche Pool")
        row.hiv = get_pool_test_result(doc, pool_no, "HIV Roche Pool")
        row.hcv = get_pool_test_result(doc, pool_no, "AHCV Roche Pool")

        ca_125_value = get_actual_value(doc, "CA 125 Activity- Roche", pool_no=pool_no, dilution_present=True)
        row.ca_125 = ca_125_value if ca_125_value else "NA"

        cea_value = get_actual_value(doc, "CEA Activity- Roche", pool_no=pool_no, dilution_present=True)
        row.cea = cea_value if cea_value else "NA"

        ca_72_4_value = get_actual_value(doc, "CA 72-4 Activity- Roche Pool", pool_no=pool_no, dilution_present=True)
        row.ca_72_4 = ca_72_4_value if ca_72_4_value else "NA"

    return doc


#BUILD FINAL SUMMARY TABLES — ONLY WHEN WAITING STATUS IS COMPLETED
@frappe.whitelist()
def build_final_summary_tables(name):
    frappe.db.sql("SELECT name FROM `tabSample Registration` WHERE name=%s FOR UPDATE", (name,))
    doc = frappe.get_doc("Sample Registration", name)

    if doc.waiting_status != "Completed":
        return [False, "Results are not yet complete. Summary tables can only be generated once waiting status is 'Completed'."]

    build_cancer_fluid_result(doc)
    build_cf_pool_result(doc)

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

    wb = openpyxl.Workbook()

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
        ("ca_15_3_uml", "CA 15-3 (U/ML)"),
        ("ca_19_9_uml", "CA 19-9 (U/ML)"),
        ("_contamination_wrt_ca_15_3", "% Contamination w.r.t CA 15-3"),
        ("ca_125_kuml", "CA 125 (KU/ML)"),
        ("cea_mgl", "CEA (mg/L)"),
        ("ca_72_4_uml", "CA 72-4 (U/ML)"),
        ("ca_125_kuml_eliza", "CA 125 (KU/ML) (Eliza)"),
        ("quantitation_results_for_crp", "Quantitation Results for CRP"),
        ("date_of_result_release_for_ca_125", "Date of Result Release for CA 125"),
        ("time_of_result_release_for_ca_125", "Time of Result Release for CA 125"),
        ("ca_72_4_uml_i", "CA 72-4 (U/ML) (I)"),
    ]

    for col_idx, (fieldname, label) in enumerate(individual_columns, start=1):
        cell = ws1.cell(row=1, column=col_idx, value=label)
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for row_idx, row in enumerate(doc.cancer_fluid_result, start=2):
        for col_idx, (fieldname, label) in enumerate(individual_columns, start=1):
            value = getattr(row, fieldname, None)
            cell = ws1.cell(row=row_idx, column=col_idx, value=value if value not in (None, "") else "")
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
        ("ca_125", "CA 125 (KU/ML)"),
        ("cea", "CEA (mg/L)"),
        ("ca_72_4", "CA 72-4 (U/ML)"),
    ]

    for col_idx, (fieldname, label) in enumerate(pool_columns, start=1):
        cell = ws2.cell(row=1, column=col_idx, value=label)
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for row_idx, row in enumerate(doc.cf_pool_result, start=2):
        for col_idx, (fieldname, label) in enumerate(pool_columns, start=1):
            value = getattr(row, fieldname, None)
            cell = ws2.cell(row=row_idx, column=col_idx, value=value if value not in (None, "") else "")
            cell.font = body_font

    # ---- Column widths, both sheets ----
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
sample_description_code_map = {
    "Cancer Fluid": "C",
}


#BUILD THE CURRENT SERIES PREFIX (e.g. "26C" or "JAN26C")
def get_series_prefix(sample_description, posting_date=None, include_month=False):
    date = frappe.utils.getdate(posting_date) if posting_date else frappe.utils.getdate(nowdate())
    yy = str(date.year)[-2:]

    code = sample_description_code_map.get(sample_description)
    if not code:
        frappe.throw(f"No series code configured for sample description: {sample_description}")

    if include_month:
        month_abbr = date.strftime("%b").upper()   # JAN, FEB, MAR...
        return f"{month_abbr}{yy}{code}"

    return f"{yy}{code}"


#FIND THE HIGHEST EXISTING SAMPLE NUMBER FOR THIS PREFIX, ACROSS BOTH MULTI-ENTRY (end_sample_id)
#AND SINGLE-ENTRY (sample_id) REGISTRATIONS, EXCLUDING THE CURRENT DOC (for edits)
def get_next_sample_number(prefix, exclude_name=None):
    pattern = f"{prefix}%"

    end_filters = "end_sample_id LIKE %s"
    single_filters = "sample_id LIKE %s"
    end_params = [pattern]
    single_params = [pattern]

    if exclude_name:
        end_filters += " AND name != %s"
        single_filters += " AND name != %s"
        end_params.append(exclude_name)
        single_params.append(exclude_name)

    max_end = frappe.db.sql(
        f"""SELECT end_sample_id FROM `tabSample Registration`
            WHERE {end_filters}
            ORDER BY end_sample_id DESC LIMIT 1""",
        tuple(end_params)
    )
    max_single = frappe.db.sql(
        f"""SELECT sample_id FROM `tabSample Registration`
            WHERE {single_filters}
            ORDER BY sample_id DESC LIMIT 1""",
        tuple(single_params)
    )

    candidates = []
    if max_end:
        candidates.append(max_end[0][0])
    if max_single:
        candidates.append(max_single[0][0])

    if not candidates:
        return 1

    highest_num = 0
    for sample_id in candidates:
        match = re.match(rf"^{re.escape(prefix)}(\d+)$", sample_id.strip())
        if match:
            num = int(match.group(1))
            if num > highest_num:
                highest_num = num

    return highest_num + 1


#WHITELISTED ENDPOINT — JS CALLS THIS TO AUTO-POPULATE start_sample_id ON A NEW DOC
@frappe.whitelist()
def get_next_start_sample_id(sample_description, include_month=False, posting_date=None, width=5):
    include_month = frappe.utils.cint(include_month)
    width = frappe.utils.cint(width) or 5

    prefix = get_series_prefix(sample_description, posting_date, bool(include_month))
    next_number = get_next_sample_number(prefix)

    return f"{prefix}{str(next_number).zfill(width)}"


#------------------------------------------------------------------#
#----------------------POOL NO GENERATION CODE---------------------#
#------------------------------------------------------------------#
#BUILD POOL NO FROM A ROW'S start_sample_id AND end_sample_id
def build_pool_no(start_sample_id, end_sample_id):
    def split_id(sample_id):
        match = re.match(r"^(.*?)(\d+)$", sample_id.strip())
        if not match:
            frappe.throw(f"Invalid Sample ID format: {sample_id}")
        prefix, num = match.groups()
        return prefix, num   # keep num as the original zero-padded string

    start_prefix, start_num = split_id(start_sample_id)
    end_prefix, end_num = split_id(end_sample_id)

    if start_prefix != end_prefix:
        frappe.throw("Start and End Sample ID prefixes must match to build Pool No.")

    return f"{start_prefix}/{start_num}-{end_num}"




class SampleRegistration(Document):

    def autoname(self):
        self.name = make_autoname(".#####")
    

    def validate(self):
        if self.sample_description == "Cancer Fluid":
            if self.registration_type == "Multiple Entry" and self.start_sample_id and self.end_sample_id:
                self.validate_sample_id_series()
            elif self.registration_type == "Single Entry" and self.sample_id:
                self.validate_single_sample_id_series()
            
            self.validate_and_set_pool_nos()

    def validate_and_set_pool_nos(self):
        for row in self.pool_details:
            if row.start_sample_id and row.end_sample_id:
                row.pool_no = build_pool_no(row.start_sample_id, row.end_sample_id)   # ✅ always recompute, don't trust manual input

    def validate_sample_id_series(self):
        def split_id(sample_id):
            match = re.match(r"^(.*?)(\d+)$", sample_id.strip())
            if not match:
                frappe.throw(f"Invalid Sample ID format: {sample_id}")
            prefix, num = match.groups()
            return prefix, int(num), len(match.group(2))

        start_prefix, start_num, start_width = split_id(self.start_sample_id)
        end_prefix, end_num, _ = split_id(self.end_sample_id)

        if start_prefix != end_prefix:
            frappe.throw("Start and End Sample ID prefixes must match.")
        if start_num > end_num:
            frappe.throw("Start Sample ID cannot be greater than End Sample ID.")

        # ✅ confirm the prefix actually belongs to the current series
        include_month = True   # flip to True if you adopt the month-inclusive format
        expected_prefix = get_series_prefix(self.sample_description, self.get("posting_date"), include_month)

        if start_prefix != expected_prefix:
            frappe.throw(
                f"Sample ID prefix '{start_prefix}' does not match the current series prefix "
                f"'{expected_prefix}'. Please check the Sample Description and dates."
            )

        # ✅ confirm this range picks up where the ongoing series actually left off
        next_expected_number = get_next_sample_number(expected_prefix, exclude_name=self.name)
        if start_num < next_expected_number:
            frappe.throw(
                f"Start Sample ID is behind the current ongoing series. "
                f"The next expected number is {expected_prefix}{str(next_expected_number).zfill(start_width)}."
            )
    
    def validate_single_sample_id_series(self):
        def split_id(sample_id):
            match = re.match(r"^(.*?)(\d+)$", sample_id.strip())
            if not match:
                frappe.throw(f"Invalid Sample ID format: {sample_id}")
            prefix, num = match.groups()
            return prefix, int(num), len(match.group(2))

        prefix, num, width = split_id(self.sample_id)

        include_month = False   # flip to True if you adopt the month-inclusive format
        expected_prefix = get_series_prefix(self.sample_description, self.get("posting_date"), include_month)

        if prefix != expected_prefix:
            frappe.throw(
                f"Sample ID prefix '{prefix}' does not match the current series prefix "
                f"'{expected_prefix}'. Please check the Sample Description and dates."
            )

        next_expected_number = get_next_sample_number(expected_prefix, exclude_name=self.name)
        if num < next_expected_number:
            frappe.throw(
                f"Sample ID is behind the current ongoing series. "
                f"The next expected number is {expected_prefix}{str(next_expected_number).zfill(width)}."
            )

    def after_insert(self):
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

                #Multiple Entry Individual Sample ID Entry
                for row in self.test_profile:
                    profile_doc = frappe.get_doc("Profile Master", row.profile)
                    
                    #individual sample test table
                    for row in profile_doc.individual_sample_tests:
                        if row.test_name == "CA 15-3 Activity- Roche":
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
                                if testrow.test_name in ["CEA Activity- Roche", "CA 125 Activity- Roche"]:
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
                                            "dilution": "100 DIL",
                                            "test_name": testrow.test_name,
                                            "volume_after_qc": self.volume_after_qc
                                        })
                                        new_entry.insert(ignore_permissions=True)

                                if testrow.test_name in ["CA 72-4 Activity- Roche Pool", "HBsAg Roche Pool", "HIV Roche Pool", "AHCV Roche Pool"]:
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
                                            "dilution": "10 DIL",
                                            "test_name": testrow.test_name,
                                            "volume_after_qc": self.volume_after_qc
                                        })
                                        new_entry.insert(ignore_permissions=True)
                        self.pool_entry_count = len(self.pool_details) * 6
                        # self.save()
                        safe_save(self, ignore_permissions=True)