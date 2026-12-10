# Copyright (c) 2026, Astha and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import cstr


#MAP FOR ALL INDIVIDUAL TESTS
test_count_field = {
    "CA15-3 2": "count",
    "CA19-9": "ca_19_9_count",
    "CA72-4": "ca_72_4_and_id_count",
    "HBSAGII": "hbsag_count",
    "AHIV": "hiv_count",
    "A HCV2": "hcv_count",
}

test_completed_field = {
    "CA15-3 2": "ca_15_3_completed",
    "CA19-9": "ca_19_9_completed",
    "CA72-4": "ca_72_4_and_id_completed",
    "HBSAGII": "hbsag_completed",
    "AHIV": "hiv_completed",
    "A HCV2": "hcv_complted",
}


#MAP FOR POOL INDIVIDUAL SAMPLE TESTING
pool_individual_count_field = {
    "HBSAGII": "pool_sample_count",
    "AHIV": "pool_sample_count",
    "A HCV2": "pool_sample_count",
    "CA72-4": "pool_sample_count",
    "CA125": "pool_sample_count",
    "CEA": "pool_sample_count",
}

pool_individual_completed_field = {
    "HBSAGII": "pool_sample_completed",
    "AHIV": "pool_sample_completed",
    "A HCV2": "pool_sample_completed",
    "CA72-4": "pool_sample_completed",
    "CA125": "pool_sample_completed",
    "CEA": "pool_sample_completed",
}

class TestResultEntry(Document):
	pass


def _is_blank(val):
    """True if val is None or an empty/whitespace-only string."""
    return val is None or cstr(val).strip() == ""
 
 
def _validate_required_fields(doc):
    """
    Ensures a record being submitted has both `value` and `actual_value`
    populated. Called from before_submit so it also covers bulk submits
    (Frappe still runs doctype hooks once per selected document), and so
    a missing value blocks the submit transaction before on_submit's
    counters are touched.
    """
    missing = []
    if _is_blank(getattr(doc, "value", None)):
        missing.append("Value")
    if _is_blank(getattr(doc, "actual_value", None)):
        missing.append("Actual Value")
 
    if missing:
        frappe.throw(
            frappe._(
                "Cannot submit {0}: {1} must be set before submission."
            ).format(doc.name or "this record", " and ".join(missing))
        )


def _atomic_increment_and_read(parent_name, completed_field, count_field):
    """
    Atomically increments completed_field by 1 on Sample Registration,
    then reads back completed_field and count_field with a row lock
    so the equality check below can't race with another submission.
    Returns (completed_value, count_value).
    """
    frappe.db.sql(
        f"""UPDATE `tabSample Registration`
            SET `{completed_field}` = COALESCE(`{completed_field}`, 0) + 1
            WHERE name = %s""",
        (parent_name,),
    )

    completed_value, count_value = frappe.db.get_value(
        "Sample Registration",
        parent_name,
        [completed_field, count_field],
        for_update=True,
    )
    return completed_value, count_value


def on_submit(doc, method):
    # Load parent Sample Registration
    # parent = frappe.get_doc("Sample Registration", doc.sample_registartion)

    if doc.amended_from:
        return

    # ✅ Block submit if required fields are missing, before touching any counters
    if _is_blank(getattr(doc, "value", None)) or _is_blank(getattr(doc, "actual_value", None)):
        _validate_required_fields(doc)

    parent_name = doc.sample_registartion

    managed_screening = bool(frappe.db.get_value(
        "Sample Registration",
        parent_name,
        "custom_screening_state",
        for_update=True
    ))
    screening_ready = False
    
    
    #FOR POOL
        #COUNT AND COMPARE TOTAL AND COMPLETED TEST RESULTS
            #IF ALL ARE COMPLETED (TOTAL = COMPLETED) THEN CALL FUNCTION
            #ELSE JUST INCREMENT COMPLETED IF ANY POOL TEST IS SUBMITTED
    if doc.pool_no:
        if not _is_blank(doc.actual_value):
            # parent.pool_completed = (parent.pool_completed or 0) + 1
            pool_completed, pool_entry_count = _atomic_increment_and_read(
                parent_name, "pool_completed", "pool_entry_count"
            )
        else:
            pool_completed, pool_entry_count = frappe.db.get_value(
                "Sample Registration", parent_name,
                ["pool_completed", "pool_entry_count"], for_update=True
            )
        
        # ✅ always push the fresh value so the form field is current, regardless of completion
        frappe.publish_realtime(
            event="field_update",
            message={"registration": parent_name, "fieldname": "pool_completed", "value": pool_completed},
            user=frappe.session.user,
                after_commit=True
        )

        
        if pool_entry_count == pool_completed:
            screening_ready = True
        if not managed_screening and pool_entry_count == pool_completed:
            frappe.publish_realtime(
                event="pool_result_ready",
                message={"registration": parent_name, "test_name": None},
                user=frappe.session.user,
                after_commit=True
            )

    if doc.sample_id:

        #HOOK TO APPEND POOL INDIVIDUAL SAMPLE TEST RESULTS
        if doc.dilution:
            countField = pool_individual_count_field.get(doc.test_name)
            completedField = pool_individual_completed_field.get(doc.test_name)
            if not countField or not completedField:
                frappe.throw(f"No mapping defined for test: {doc.test_name}")
            
            # Increment completed field only if actual_value is present
            if not _is_blank(doc.actual_value):
                # setattr(parent, completedField, (getattr(parent, completedField) or 0) + 1)
                completed_value, count_value = _atomic_increment_and_read(
                    parent_name, completedField, countField
                )
            else:
                completed_value, count_value = frappe.db.get_value(
                    "Sample Registration", parent_name,
                    [completedField, countField], for_update=True
                )
            
            frappe.publish_realtime(
                event="field_update",
                message={"registration": parent_name, "fieldname": completedField, "value": completed_value},
                user=frappe.session.user,
                after_commit=True
            )

            # ✅ When completed == count, publish realtime
            # if getattr(parent, completedField) == getattr(parent, countField):
            if completed_value == count_value:
                screening_ready = True
            if not managed_screening and completed_value == count_value:
                frappe.publish_realtime(
                    event="pool_individual_results_ready",
                    message={"registration": parent_name, "test_name": doc.test_name},
                    user=frappe.session.user,
                after_commit=True
                )
        
        #HOOK TO APPEND ALL INDIVIDUAL SAMPLE TEST RESULTS 
        else:
            count_field = test_count_field.get(doc.test_name)
            completed_field = test_completed_field.get(doc.test_name)

            if not count_field or not completed_field:
                frappe.throw(f"No mapping defined for test: {doc.test_name}")

            # Increment completed field only if actual_value is present
            if not _is_blank(doc.actual_value):
                # setattr(parent, completed_field, (getattr(parent, completed_field) or 0) + 1)
                completed_value, count_value = _atomic_increment_and_read(
                    parent_name, completed_field, count_field
                )
            else:
                completed_value, count_value = frappe.db.get_value(
                    "Sample Registration", parent_name,
                    [completed_field, count_field], for_update=True
                )
            
            frappe.publish_realtime(
                event="field_update",
                message={"registration": parent_name, "fieldname": completed_field, "value": completed_value},
                user=frappe.session.user,
                after_commit=True
            )

            # ✅ When completed == count, publish realtime
            # if getattr(parent, completed_field) == getattr(parent, count_field):
            if completed_value == count_value:
                screening_ready = True
            if not managed_screening and completed_value == count_value:
                frappe.publish_realtime(
                    event="results_ready",
                    message={"registration": parent_name, "test_name": doc.test_name},
                    user=frappe.session.user,
                after_commit=True
                )
    # ✅ Save once, ignoring version mismatch
    # parent.flags.ignore_version = True
    # parent.save(ignore_permissions=True)

    if managed_screening and screening_ready:
        from ybl.screening_coordinator import enqueue_screening
        enqueue_screening(parent_name)
