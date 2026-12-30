import frappe
import inspect
import json
import hashlib

from pathlib import Path

VAL = Path("/mnt/data/ybl-validation-bench")

frappe.init(
    site="ybl-validation.local",
    sites_path=str(VAL / "sites")
)

frappe.connect()

try:

    target = frappe.db.sql(
        "SELECT DATABASE(), @@port, @@datadir"
    )[0]

    assert target[0] == "ybl_recovery_validation"
    assert int(target[1]) == 3307
    assert str(target[2]).startswith(
        str(VAL / "mariadb/data/")
    )

    from ybl.ybl.doctype.sample_registration import (
        sample_registration as sr
    )

    source = Path(inspect.getfile(sr))

    assert str(source.resolve()).startswith(
        str(VAL / "apps/ybl") + "/"
    )

    digest = hashlib.sha256(
        source.read_bytes()
    ).hexdigest()

    assert digest == (
        "9245c83629f2a63296df8421c576a1833"
        "e801f017af4b3ca0ba150c2d847a02d"
    )

    print("Optimized source checksum: PASS")

    frappe.set_user("Administrator")

    print("\n===== TRANSACTION SETTINGS =====")

    print(frappe.db.sql(
        "SELECT @@tx_isolation, @@autocommit"
    ))

    print("\n===== SAFE SAVE IMPLEMENTATION =====")

    print(inspect.getsource(sr.safe_save))

    REG = "00035"

    doc = frappe.get_doc(
        "Sample Registration", REG
    )

    original_waiting = doc.waiting_status
    original_state = doc.custom_screening_state

    assert doc.docstatus == 0

    def summary_snapshot():

        d = frappe.get_doc(
            "Sample Registration", REG
        )

        return json.dumps({
            "individual": [
                r.as_dict()
                for r in d.cancer_fluid_result
            ],
            "pool": [
                r.as_dict()
                for r in d.cf_pool_result
            ]
        }, default=str, sort_keys=True)

    baseline = summary_snapshot()

    def check_rejection(label, waiting, state, expected):

        frappe.db.set_value(
            "Sample Registration",
            REG,
            {
                "waiting_status": waiting,
                "custom_screening_state": state
            },
            update_modified=False
        )

        result = sr.build_final_summary_tables(REG)

        print("\nCASE:", label)
        print("Response:", result)

        assert result[0] is False, result

        assert expected.lower() in str(
            result[1]
        ).lower(), result

        assert summary_snapshot() == baseline

        print("Summary tables unchanged: PASS")

        frappe.db.rollback()

        print("RESULT: PASS")

    check_rejection(
        "Waiting status incomplete",
        "Incomplete",
        None,
        "Results are not yet complete"
    )

    check_rejection(
        "Screening stages incomplete",
        "Completed",
        json.dumps({
            "version": 1,
            "completed": {}
        }),
        "Screening is incomplete"
    )

    check_rejection(
        "Invalid screening state version",
        "Completed",
        json.dumps({
            "version": 999,
            "completed": {}
        }),
        "Invalid screening state"
    )

    restored = frappe.get_doc(
        "Sample Registration", REG
    )

    assert restored.waiting_status == original_waiting
    assert restored.custom_screening_state == original_state

    assert summary_snapshot() == baseline

    print("\nState restoration: PASS")

    print("\n===== IDENTIFIER COMPATIBILITY =====")

    rows = frappe.get_all(
        "Test Result Entry",
        fields=[
            "sample_id",
            "pool_no",
            "test_name"
        ],
        limit_page_length=0
    )

    non_ascii = 0
    control_characters = 0
    punctuation = set()

    for row in rows:

        for field in (
            "sample_id",
            "pool_no",
            "test_name"
        ):

            value = row.get(field)

            if not value:
                continue

            value = str(value)

            if not value.isascii():
                non_ascii += 1

            if not value.isprintable():
                control_characters += 1

            punctuation.update(
                c for c in value
                if not c.isalnum()
            )

    print("Test Result Entries inspected:", len(rows))
    print("Non-ASCII values:", non_ascii)
    print("Non-printable values:", control_characters)
    print("Special characters:", repr(sorted(punctuation)))

    print("\n===== FINAL SAFEGUARD TESTS COMPLETED =====")

finally:

    frappe.db.rollback()
    frappe.destroy()
