import re

import frappe


# ==========================================================
# CONFIGURATION — doctype / field names (change them here only)
# ==========================================================

MACHINE_DOCTYPE = "Machine"
MACHINE_ID_FIELD = "machine_id"
MACHINE_PORT_FIELD = "port_no"

TEST_MASTER = "Test Master"
TEST_TYPE_FIELD = "test_type"
INSTRUMENTAL_TEST_TYPE = "Instrumental"

MACHINE_MAPPING_TABLE = "machine_test_mapping"      # child table on Test Master
MAPPING_MACHINE_FIELD = "machine_id"                # column in that child table
MAPPING_TEST_CODE_FIELD = "test_code"               # column in that child table

REGISTRATION_DOCTYPE = "Sample Registration"
DILUTION_TABLE_FIELD = "test_dilution"              # child table on Sample Registration
DILUTION_TEST_FIELD = "test_name"                   # column in that child table
DILUTION_FACTOR_FIELD = "dilution_factor"           # column in that child table


# ==========================================================
# ACTUAL VALUE RULES
#
# Port of the Test Result Entry client script's `value` trigger.
# The ONLY change: the dilution factor no longer comes from
# Test Master — it comes from the Sample Registration
# `test_dilution` table (falling back to the entry's own
# `dilution` text, e.g. "10 DIL", when the table has no row).
# ==========================================================

# POOL_DIRECT_TESTS = {
#     "HBsAg Roche Pool",
#     "HIV Roche Pool",
#     "AHCV Roche Pool",
#     "HBsAg Roche",
#     "HIV Roche",
#     "AHCV Roche",
# }

# DILUTION_DIV_1000_TESTS = {
#     "CEA Activity- Roche",
#     "CA 125 Activity- Roche",
# }

# CA_19_9 = "CA 19-9 Activity- Roche"
# CA_15_3 = "CA 15-3 Activity- Roche"

POOL_DIRECT_TESTS = {
    "HBSAGII Pool",
    "AHIV Pool",
    "A HCV2 Pool",
    "HBSAGII",
    "AHIV",
    "A HCV2",
}
 
DILUTION_DIV_1000_TESTS = {
    "CEA Pool",
    "CA125 Pool",
}
 
CA_19_9 = "CA19-9"
CA_15_3 = "CA15-3 2"


# ==========================================================
# SMALL HELPERS
# ==========================================================

def _is_blank_value(value):
    """
    A Test Result Entry is 'pending' while its value is empty.
    A Float field stores 0 when empty, so 0 counts as empty too.
    """

    if value is None:
        return True

    if isinstance(value, str):

        text = value.strip()

        if not text:
            return True

        try:
            return float(text) == 0
        except ValueError:
            return False

    try:
        return float(value) == 0
    except (TypeError, ValueError):
        return False


def _parse_factor(raw):
    """Accepts 10, "10", 2.5, or text such as "10 DIL". Returns a float > 0, else None."""

    if raw is None or raw == "":
        return None

    try:
        number = float(raw)
    except (TypeError, ValueError):

        digits = re.sub(r"\D", "", str(raw))

        if not digits:
            return None

        number = float(digits)

    return number if number > 0 else None


def _child_doctype(parent_doctype, table_fieldname):

    field = frappe.get_meta(parent_doctype).get_field(
        table_fieldname
    )

    return field.options if field else None


def normalize_pool_key(identifier):
    """
    '26C/00001-00010 Pool', 'POOL 26C/00001-00010' and the stored
    pool_no '26C/00001-00010' all become '26C0000100010'.
    """

    text = str(identifier or "").upper().replace("POOL", "")

    return re.sub(r"[^A-Z0-9]", "", text)


def is_pool_identifier(identifier):

    return "POOL" in str(identifier or "").upper()


# ==========================================================
# MACHINE + TEST LOOKUP
# ==========================================================

def resolve_machine(machine_id=None, listener_port=None):
    """
    Returns the Machine Master row as a dict, or None.
    machine_id (HL7 instrument_serial / ASTM instrument_code)
    is tried first, the listener port second.
    """

    if machine_id:

        row = frappe.db.get_value(
            MACHINE_DOCTYPE,
            {MACHINE_ID_FIELD: str(machine_id).strip()},
            ["name", MACHINE_ID_FIELD],
            as_dict=True,
        )

        if row:
            return row

    if listener_port:

        row = frappe.db.get_value(
            MACHINE_DOCTYPE,
            {MACHINE_PORT_FIELD: listener_port},
            ["name", MACHINE_ID_FIELD],
            as_dict=True,
        )

        if row:
            return row

    return None


def get_instrumental_tests(machine, test_code):
    """
    Test Master names that this machine reports under this test_code.
    Only tests of type 'Instrumental' are returned.
    """

    child_doctype = _child_doctype(
        TEST_MASTER,
        MACHINE_MAPPING_TABLE
    )

    if not child_doctype:
        return []

    # The mapping column may hold the Machine Master name
    # (Link) or the machine_id text — accept both.
    machine_keys = list({
        machine.get("name"),
        machine.get(MACHINE_ID_FIELD),
    } - {None, ""})

    parents = frappe.get_all(
        child_doctype,
        filters={
            "parenttype": TEST_MASTER,
            "parentfield": MACHINE_MAPPING_TABLE,
            MAPPING_MACHINE_FIELD: ["in", machine_keys],
            MAPPING_TEST_CODE_FIELD: test_code,
        },
        pluck="parent",
        parent_doctype=TEST_MASTER,
    )

    if not parents:
        return []

    return frappe.get_all(
        TEST_MASTER,
        filters={
            "name": ["in", list(set(parents))],
            TEST_TYPE_FIELD: INSTRUMENTAL_TEST_TYPE,
        },
        pluck="name",
    )


# ==========================================================
# FIND THE TEST RESULT ENTRY ROWS
# ==========================================================

ENTRY_FIELDS = (
    "name, docstatus, `value`, sample_registartion, "
    "sample_id, pool_no, dilution, test_name"
)


def find_entries(test_names, sample_identifier, is_pool):

    if is_pool:

        key = normalize_pool_key(sample_identifier)

        if not key:
            return []

        return frappe.db.sql(
            f"""
            SELECT {ENTRY_FIELDS}
            FROM `tabTest Result Entry`
            WHERE docstatus < 2
              AND test_name IN %(tests)s
              AND IFNULL(pool_no, '') != ''
              AND REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(
                    UPPER(pool_no), 'POOL', ''), '/', ''), '-', ''), ' ', ''), '_', '') = %(key)s
            """,
            {"tests": tuple(test_names), "key": key},
            as_dict=True,
        )

    return frappe.db.sql(
        f"""
        SELECT {ENTRY_FIELDS}
        FROM `tabTest Result Entry`
        WHERE docstatus < 2
          AND test_name IN %(tests)s
          AND sample_id = %(sample_id)s
        """,
        {
            "tests": tuple(test_names),
            "sample_id": sample_identifier,
        },
        as_dict=True,
    )


# ==========================================================
# ACTUAL VALUE / CROSS PERCENT
# ==========================================================

def get_dilution_factor(sample_registration, test_name, entry_dilution):
    """
    1) Sample Registration -> test_dilution row for this test
    2) otherwise the number inside the entry's own dilution text
    """

    child_doctype = _child_doctype(
        REGISTRATION_DOCTYPE,
        DILUTION_TABLE_FIELD
    )

    if child_doctype and sample_registration:

        raw = frappe.db.get_value(
            child_doctype,
            {
                "parent": sample_registration,
                "parenttype": REGISTRATION_DOCTYPE,
                "parentfield": DILUTION_TABLE_FIELD,
                DILUTION_TEST_FIELD: test_name,
            },
            DILUTION_FACTOR_FIELD,
        )

        factor = _parse_factor(raw)

        if factor:
            return factor

    return _parse_factor(entry_dilution)


def compute_actual_value(entry, value):
    """
    Returns (actual_value, cross_percent).
    actual_value is None when it cannot be worked out
    (no dilution factor anywhere) — the caller then writes nothing.
    """

    test_name = entry.test_name

    # Pool / direct tests: actual_value = value
    if test_name in POOL_DIRECT_TESTS:
        return value, None

    factor = get_dilution_factor(
        entry.sample_registartion,
        test_name,
        entry.dilution
    )

    if factor is None:
        return None, None

    if entry.dilution and test_name in DILUTION_DIV_1000_TESTS:
        actual_value = (factor * value) / 1000
    else:
        actual_value = factor * value

    cross_percent = None

    if test_name == CA_19_9:

        ca_15_3 = frappe.db.get_value(
            "Test Result Entry",
            {
                "sample_registartion": entry.sample_registartion,
                "test_name": CA_15_3,
                "sample_id": entry.sample_id,
            },
            "actual_value",
        )

        try:
            ca_15_3 = float(ca_15_3)
        except (TypeError, ValueError):
            ca_15_3 = None

        if ca_15_3:
            cross_percent = (actual_value / ca_15_3) * 100

    return actual_value, cross_percent


# ==========================================================
# CORE SYNC
#
# Never raises — a failure here must not break the listener's
# insert of the raw instrument message.
# ==========================================================

def sync_instrument_result(
    sample_identifier,
    test_code,
    raw_value,
    machine_id=None,
    listener_port=None,
    unit=None,
    source_doctype=None,
    source_name=None,
    rack_no=None,
    position_no=None
):

    try:

        sample_identifier = str(sample_identifier or "").strip()
        test_code = str(test_code or "").strip()

        source = f"Source={source_doctype} {source_name}"

        # ----------------------------------------------
        # No barcode / blank sample id — logged, never guessed.
        # ----------------------------------------------

        if not sample_identifier:

            frappe.log_error(
                title=(
                    "Instrument Result - Missing "
                    "Sample ID (possible no-barcode sample)"
                ),
                message=(
                    f"machine={machine_id!r}, "
                    f"port={listener_port!r}, "
                    f"test_code={test_code!r}, "
                    f"raw_value={raw_value!r}, "
                    f"rack_no={rack_no!r}, "
                    f"position_no={position_no!r}. "
                    f"Result NOT written. {source}"
                ),
            )

            return

        if not test_code:
            return

        # ----------------------------------------------
        # Which machine sent it?
        # ----------------------------------------------

        machine = resolve_machine(
            machine_id,
            listener_port
        )

        if not machine:

            frappe.log_error(
                title="Instrument Result - Unknown Machine",
                message=(
                    f"No Machine Master found for "
                    f"machine_id={machine_id!r} / "
                    f"port={listener_port!r}. "
                    f"sample={sample_identifier!r}, "
                    f"test_code={test_code!r}. "
                    f"Result NOT written. {source}"
                ),
            )

            return

        # ----------------------------------------------
        # Which test is that code on this machine?
        # ----------------------------------------------

        test_names = get_instrumental_tests(
            machine,
            test_code
        )

        if not test_names:

            frappe.logger().info(
                f"[Instrument Sync] No Instrumental Test "
                f"Master mapped for machine="
                f"{machine.get(MACHINE_ID_FIELD)!r}, "
                f"test_code={test_code!r}. {source}"
            )

            return

        # ----------------------------------------------
        # Numeric value
        # ----------------------------------------------

        try:

            numeric_value = float(
                str(raw_value).strip()
            )

        except (TypeError, ValueError):

            frappe.logger().info(
                f"[Instrument Sync] Non-numeric value "
                f"{raw_value!r} for sample="
                f"{sample_identifier!r}, "
                f"tests={test_names}. {source}"
            )

            return

        # ----------------------------------------------
        # Which entry? Pool tubes carry "POOL" in their id
        # and match pool_no; everything else matches sample_id.
        # ----------------------------------------------

        is_pool = is_pool_identifier(
            sample_identifier
        )

        entries = find_entries(
            test_names,
            sample_identifier,
            is_pool
        )

        if not entries:

            frappe.log_error(
                title="Instrument Result - Sample Not Matched",
                message=(
                    f"{'pool_no' if is_pool else 'sample_id'}="
                    f"{sample_identifier!r}, "
                    f"tests={test_names}, "
                    f"machine={machine.get(MACHINE_ID_FIELD)!r}, "
                    f"rack_no={rack_no!r}, "
                    f"position_no={position_no!r}. "
                    f"No Test Result Entry found. "
                    f"Result NOT written. {source}"
                ),
            )

            return

        pending = [
            entry
            for entry in entries
            if entry.docstatus == 0
            and _is_blank_value(entry.value)
        ]

        if not pending:

            # Entries exist but already have a result /
            # are submitted — not an error (e.g. a re-send).
            frappe.logger().info(
                f"[Instrument Sync] Entry for "
                f"{sample_identifier!r} {test_names} "
                f"already has a result. {source}"
            )

            return

        if len(pending) > 1:

            frappe.log_error(
                title="Instrument Result - Ambiguous Match",
                message=(
                    f"{sample_identifier!r} matched "
                    f"{len(pending)} pending Test Result "
                    f"Entry rows: "
                    f"{[row.name for row in pending]}. "
                    f"Result NOT written — needs manual "
                    f"resolution. {source}"
                ),
            )

            return

        entry_name = pending[0].name

        # ----------------------------------------------
        # Lock the row and re-check it is still pending
        # (another result may have filled it a moment ago).
        # ----------------------------------------------

        locked = frappe.db.sql(
            """
            SELECT name, docstatus, `value`
            FROM `tabTest Result Entry`
            WHERE name = %s
            FOR UPDATE
            """,
            (entry_name,),
            as_dict=True,
        )

        if (
            not locked
            or locked[0].docstatus != 0
            or not _is_blank_value(locked[0].value)
        ):
            return

        doc = frappe.get_doc(
            "Test Result Entry",
            entry_name
        )

        actual_value, cross_percent = (
            compute_actual_value(
                doc,
                numeric_value
            )
        )

        if actual_value is None:

            frappe.log_error(
                title=(
                    "Instrument Result - "
                    "Dilution Factor Missing"
                ),
                message=(
                    f"No dilution factor found for test "
                    f"{doc.test_name!r} in Sample "
                    f"Registration {doc.sample_registartion!r} "
                    f"(test_dilution table) or on the entry. "
                    f"Entry {entry_name} left empty. "
                    f"value={numeric_value}. {source}"
                ),
            )

            return

        doc.value = numeric_value
        doc.actual_value = actual_value

        if cross_percent is not None:
            doc.cross_percent = cross_percent

        if unit and not doc.get("unit"):
            doc.unit = unit

        doc.flags.ignore_version = True

        doc.save(ignore_permissions=True)

        try:

            doc.add_comment(
                "Info",
                (
                    f"Result auto-filled from "
                    f"{source_doctype} {source_name} "
                    f"(machine "
                    f"{machine.get(MACHINE_ID_FIELD)}, "
                    f"test code {test_code})."
                ),
            )

        except Exception:
            pass

        frappe.logger().info(
            f"[Instrument Sync] Wrote value="
            f"{numeric_value} actual_value="
            f"{actual_value} to {entry_name}. {source}"
        )

    except Exception:

        frappe.log_error(
            title="Instrument Result Sync Error",
            message=frappe.get_traceback(),
        )

# ==========================================================
# CALLED BY THE TEST RESULT ENTRY CLIENT SCRIPT
#
# One calculation for manual entry and for instrument results,
# so the rules live only in compute_actual_value() above.
# ==========================================================
 
@frappe.whitelist()
def calculate_actual_value(
    sample_registartion,
    test_name,
    value,
    sample_id=None,
    dilution=None
):
 
    if not sample_registartion or not test_name:
        return {}
 
    if not frappe.has_permission(
        REGISTRATION_DOCTYPE,
        "read",
        sample_registartion
    ):
        frappe.throw("Not permitted")
 
    try:
        number = float(value)
    except (TypeError, ValueError):
        return {}
 
    entry = frappe._dict(
        test_name=test_name,
        sample_registartion=sample_registartion,
        sample_id=sample_id or "",
        dilution=dilution or "",
    )
 
    actual_value, cross_percent = compute_actual_value(
        entry,
        number
    )
 
    return {
        "actual_value": actual_value,
        "cross_percent": cross_percent,
    }

# ==========================================================
# ADAPTERS — called from doc_events (after_insert) in hooks.py
# ==========================================================

def sync_from_hl7_result(doc, method=None):

    sync_instrument_result(
        sample_identifier=doc.sample_barcode,
        test_code=doc.test_code,
        raw_value=doc.result_value,
        machine_id=doc.instrument_serial,
        listener_port=None,
        unit=None,
        source_doctype="HL7 Result",
        source_name=doc.name,
        rack_no=doc.get("rack_no"),
        position_no=None,
    )


def sync_from_astm_listener_result(doc, method=None):

    sync_instrument_result(
        sample_identifier=doc.sample_id,
        test_code=doc.test_code,
        raw_value=doc.result_value,
        machine_id=doc.instrument_code,
        listener_port=doc.get("listener_port"),
        unit=doc.get("result_unit"),
        source_doctype=doc.doctype,
        source_name=doc.name,
        rack_no=doc.get("rack_no"),
        position_no=doc.get("position_no"),
    )


# ==========================================================
# RE-RUN A STORED LISTENER RESULT (bench console helper)
#
#   from ybl.ybl.instrument_result_sync import resync_listener_result
#   resync_listener_result("HL7 Result", "<name>")
#   frappe.db.commit()
# ==========================================================

def resync_listener_result(source_doctype, source_name):

    doc = frappe.get_doc(source_doctype, source_name)

    if source_doctype == "HL7 Result":
        sync_from_hl7_result(doc)
    else:
        sync_from_astm_listener_result(doc)

# ==========================================================
#FETCHING RESULT FROM PAST MACHINE LISTENER RECORDS
# ==========================================================
LISTENER_SOURCES = [
    ("HL7 Result", "sample_barcode", "sync_from_hl7_result"),
    ("ASTM Listener Result", "sample_id", "sync_from_astm_listener_result"),
]


def _pending_entries(registration):
    rows = frappe.db.sql(
        """
        SELECT name, sample_id, pool_no, `value`
        FROM `tabTest Result Entry`
        WHERE sample_registartion = %s
          AND docstatus = 0
        """,
        (registration,),
        as_dict=True,
    )

    return [row for row in rows if _is_blank_value(row.value)]


@frappe.whitelist()
def fetch_results_for_registration(registration):
    from frappe.utils.background_jobs import is_job_enqueued

    if not frappe.has_permission("Sample Registration", "write", registration):
        frappe.throw("Not permitted")

    pending = len(_pending_entries(registration))

    if not pending:
        return {
            "queued": False,
            "message": "There is no empty Test Result Entry for this registration."
        }

    job_id = f"fetch_machine_results_{registration}"

    if is_job_enqueued(job_id):
        return {
            "queued": False,
            "message": "A fetch for this registration is already running."
        }

    # Many stored results can take minutes, so it runs in the background and sends a message when it is done.
    frappe.enqueue(
        "ybl.instrument_result_sync.run_fetch_for_registration",
        queue="long",
        timeout=3600,
        job_id=job_id,
        registration=registration,
        user=frappe.session.user,
    )

    return {
        "queued": True,
        "message": (
            f"Fetching results for {pending} empty entries in the background. "
            "You will get a message when it is done."
        )
    }


def run_fetch_for_registration(registration, user=None):
    try:

        pending = _pending_entries(registration)
        before = len(pending)

        sample_ids = sorted({row.sample_id for row in pending if row.sample_id})
        pool_keys = sorted({normalize_pool_key(row.pool_no) for row in pending if row.pool_no})

        checked = 0

        for doctype, id_field, adapter_name in LISTENER_SOURCES:

            if not frappe.db.exists("DocType", doctype):
                continue

            names = []

            # individual samples: the barcode equals the Sample ID
            if sample_ids:
                names += frappe.get_all(
                    doctype,
                    filters={id_field: ["in", sample_ids]},
                    pluck="name",
                    order_by="creation asc",
                )

            # pool tubes: the label contains POOL (same normalisation as the live sync)
            if pool_keys:
                names += frappe.db.sql_list(
                    f"""
                    SELECT name
                    FROM `tab{doctype}`
                    WHERE UPPER(`{id_field}`) LIKE '%%POOL%%'
                      AND REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(
                            UPPER(`{id_field}`), 'POOL', ''), '/', ''), '-', ''), ' ', ''), '_', '') IN %(keys)s
                    ORDER BY creation ASC
                    """,
                    {"keys": tuple(pool_keys)},
                )

            adapter = globals()[adapter_name]

            # oldest first, like the live flow: an entry takes the first result that arrived for it
            for position, name in enumerate(names, start=1):
                adapter(frappe.get_doc(doctype, name))
                checked += 1

                if position % 50 == 0:
                    frappe.db.commit()

            frappe.db.commit()

        after = len(_pending_entries(registration))
        filled = before - after

        message = (
            f"Checked {checked} machine result record(s).<br>"
            f"<b>{filled}</b> empty entr{'y was' if filled == 1 else 'ies were'} filled, "
            f"<b>{after}</b> still empty.<br><br>"
            "An entry stays empty when its result has not arrived yet or its test code is not mapped. "
            "See the Error Log (titles starting with \"Instrument Result\")."
        )

        frappe.publish_realtime(
            "msgprint",
            {
                "title": "Fetch Machine Results",
                "message": message,
                "indicator": "green" if filled else "orange",
            },
            user=user,
        )

    except Exception:

        frappe.log_error(
            title="Fetch Machine Results Error",
            message=frappe.get_traceback(),
        )

        frappe.publish_realtime(
            "msgprint",
            {
                "title": "Fetch Machine Results",
                "message": "Something went wrong. See the Error Log (\"Fetch Machine Results Error\").",
                "indicator": "red",
            },
            user=user,
        )
