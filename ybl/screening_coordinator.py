import json

import frappe

from ybl.ybl.doctype.sample_registration import sample_registration as sr


STATE_FIELD = "custom_screening_state"


def is_complete(rows, expected, value_field="actual_value"):
    if expected <= 0 or len(rows) != expected:
        return False

    seen = set()

    for r in rows:
        identity = r.pool_no or r.sample_id

        if not identity or not r.test_name:
            return False

        key = (identity, r.test_name)

        if key in seen:
            return False

        seen.add(key)

        if r.docstatus != 1:
            return False

        for field in {"actual_value", value_field}:
            value = r.get(field)

            if value is None or str(value).strip() == "":
                return False

    return True


def require_success(result):
    if not result or not result[0]:
        frappe.throw("Screening failed: " + str(result))


def run_screening(name, stage=None, test=None):
    frappe.db.sql(
        "SELECT name FROM `tabSample Registration` "
        "WHERE name=%s FOR UPDATE",
        (name,)
    )

    doc = frappe.get_doc("Sample Registration", name)

    if doc.docstatus != 0 or doc.status != "Received":
        return

    raw_state = doc.get(STATE_FIELD)

    # Existing registrations require explicit initialization.
    if not raw_state:
        return

    state = json.loads(raw_state)

    if state.get("version") != 1:
        frappe.throw("Invalid screening state version")

    completed = state.setdefault("completed", {})
    changed = []

    def mark(key):
        completed[key] = str(frappe.utils.now_datetime())
        changed.append(key)

        frappe.db.set_value(
            "Sample Registration",
            name,
            STATE_FIELD,
            json.dumps(state),
            update_modified=False
        )

    def get_rows():
        return frappe.get_all(
            "Test Result Entry",
            filters={
                "sample_registartion": name,
                "docstatus": ["!=", 2]
            },
            fields=[
                "name",
                "sample_id",
                "pool_no",
                "test_name",
                "dilution",
                "actual_value",
                "cross_percent",
                "docstatus"
            ]
        )

    def individual_rows(rows, test_name):
        return [
            r for r in rows
            if r.test_name == test_name
            and r.sample_id
            and not r.pool_no
            and not r.dilution
        ]

    rows = get_rows()

    # Stage 1: CA15-3 screening
    if "ca15" not in completed:
        selected = individual_rows(rows, "CA15-3 2")

        if is_complete(selected, int(doc.count or 0)):
            require_success(
                sr.fetch_and_append_results(name, "CA15-3 2")
            )
            mark("ca15")
            doc.reload()

    # Stage 2: Pool screening
    if "pool" not in completed:
        selected = [r for r in rows if r.pool_no]

        if is_complete(selected, int(doc.pool_entry_count or 0)):
            require_success(
                sr.fetch_and_append_pool_results(name)
            )
            mark("pool")
            doc.reload()
            rows = get_rows()

    # Stage 3: Individual pool screening
    # CA19-9 requires both initial screening branches.
    if (
        "ca15" in completed
        and "pool" in completed
        and "pool_individual" not in completed
    ):
        selected = [
            r for r in rows
            if r.sample_id and r.dilution and not r.pool_no
        ]

        expected = int(doc.pool_sample_count or 0)

        if expected == 0 and not selected:
            created = sr.make_next_test_entry(
                doc, "CA15-3 2"
            )

            doc.ca_19_9_count = (
                int(doc.ca_19_9_count or 0) + created
            )

            sr.sort_result_child_tables(doc)
            sr.safe_save(doc, ignore_permissions=True)

            mark("pool_individual")
            doc.reload()
            rows = get_rows()

        elif is_complete(selected, expected):
            require_success(
                sr.fetch_and_append_individual_pool_results(name)
            )

            mark("pool_individual")
            doc.reload()
            rows = get_rows()

    # Downstream screening stages
    downstream = [
        (
            "ca19",
            "CA19-9",
            "ca_19_9_count",
            "pool_individual",
            "cross_percent"
        ),
        (
            "ca72",
            "CA72-4",
            "ca_72_4_and_id_count",
            "ca19",
            "actual_value"
        ),
        (
            "hbsag",
            "HBSAGII",
            "hbsag_count",
            "ca19",
            "actual_value"
        ),
        (
            "hiv",
            "AHIV",
            "hiv_count",
            "hbsag",
            "actual_value"
        ),
        (
            "hcv",
            "A HCV2",
            "hcv_count",
            "hiv",
            "actual_value"
        )
    ]

    for key, test_name, count_field, dependency, value_field in downstream:

        if key in completed or dependency not in completed:
            continue

        expected = int(doc.get(count_field) or 0)
        selected = individual_rows(rows, test_name)

        if expected == 0 and not selected:
            mark(key)
            continue

        if not is_complete(selected, expected, value_field):
            continue

        require_success(
            sr.fetch_and_append_results(name, test_name)
        )

        mark(key)
        doc.reload()
        rows = get_rows()

    if changed:
        frappe.publish_realtime(
            event="screening_completed",
            message={
                "registration": name,
                "stages": changed
            },
            doctype="Sample Registration",
            docname=name,
            after_commit=True
        )

    return changed


def enqueue_screening(name, stage=None, test=None):
    frappe.enqueue(
        "ybl.screening_coordinator.run_screening",
        queue="long",
        timeout=1800,
        enqueue_after_commit=True,
        job_id="screening-" + name,
        deduplicate=True,
        name=name
    )


def recover_pending_screening():
    registrations = frappe.get_all(
        "Sample Registration",
        filters={
            "docstatus": 0,
            "status": "Received",
            "registration_type": "Multiple Entry",
            "sample_description": "Cancer Fluid",
            "custom_screening_state": ["is", "set"]
        },
        fields=["name", "custom_screening_state"]
    )

    required = {
        "ca15", "pool", "pool_individual",
        "ca19", "ca72", "hbsag", "hiv", "hcv"
    }

    for registration in registrations:
        try:
            state = json.loads(registration.custom_screening_state)

            if state.get("version") != 1:
                continue

            completed = set(state.get("completed", {}))

            if required.issubset(completed):
                continue

            enqueue_screening(registration.name)

        except Exception:
            frappe.log_error(
                title="Screening Recovery: " + registration.name,
                message=frappe.get_traceback()
            )
