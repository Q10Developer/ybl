import frappe
import inspect
import os
import uuid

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

    assert os.path.realpath(
        inspect.getfile(sr)
    ).startswith(str(VAL / "apps/ybl") + "/")

    frappe.set_user("Administrator")

    REG = "00035"

    doc = frappe.get_doc(
        "Sample Registration", REG
    )

    template_name = frappe.get_all(
        "Test Result Entry",
        filters={
            "sample_registartion": REG,
            "docstatus": 1,
            "test_name": "CA19-9"
        },
        pluck="name",
        limit_page_length=1
    )

    assert template_name, "Template not found"

    template = frappe.get_doc(
        "Test Result Entry",
        template_name[0]
    )

    prefix = "EDGE-" + uuid.uuid4().hex[:8]

    passed = 0
    failed = 0

    def insert_result(
        sample,
        value,
        status=1,
        dilution="",
        modified="2026-12-30 10:00:00",
        test_name="CA19-9",
        cross_percent="5"
    ):

        row = frappe.copy_doc(template)

        row.name = (
            prefix + "-" + uuid.uuid4().hex[:12]
        )

        row.sample_registartion = REG
        row.sample_id = sample
        row.pool_no = ""
        row.test_name = test_name
        row.actual_value = value
        row.cross_percent = cross_percent
        row.docstatus = status
        row.dilution = dilution
        row.modified = modified

        row.db_insert()

        return row.name

    def check(
        label,
        sample,
        test_name="CA19-9",
        mode=None,
        as_dict=False
    ):

        global passed, failed

        filters = {
            "sample_registartion": REG,
            "sample_id": sample,
            "test_name": test_name
        }

        if mode is True:
            filters["dilution"] = ["!=", ""]

        elif mode is False:
            filters["dilution"] = ["in", ["", None]]

        cache = sr._SummaryResultCache(doc)

        original = sr._get_active_test_entry(
            filters,
            as_dict=as_dict
        )

        optimized = cache.get_entry(
            filters,
            as_dict=as_dict
        )

        match = original == optimized

        if match:
            passed += 1
        else:
            failed += 1

        print("\nCASE:", label)
        print("Original:", repr(original))
        print("Optimized:", repr(optimized))
        print("RESULT:", "PASS" if match else "FAIL")

    print("Database:", target[0])
    print("Registration:", REG)
    print("Synthetic prefix:", prefix)

    # 1. Submitted result

    s = prefix + "-01"
    insert_result(s, "12.5")
    check("Submitted result", s)

    # 2. Draft result only

    s = prefix + "-02"
    insert_result(s, "99", status=0)
    check("Draft result ignored", s)

    # 3. Cancelled result only

    s = prefix + "-03"
    insert_result(s, "99", status=2)
    check("Cancelled result ignored", s)

    # 4. Multiple submitted results

    s = prefix + "-04"

    insert_result(
        s, "10",
        modified="2026-12-30 09:00:00"
    )

    insert_result(
        s, "20",
        modified="2026-12-30 10:00:00"
    )

    check("Latest submitted result", s)

    # 5. Identical modification timestamps

    s = prefix + "-05"

    insert_result(s, "30")
    insert_result(s, "40")

    check("Identical modification timestamps", s)

    # 6 and 7. Dilution selection

    s = prefix + "-06"

    insert_result(s, "50", dilution="10")
    insert_result(s, "5", dilution="")

    check("Dilution present", s, mode=True)
    check("Dilution absent", s, mode=False)

    # 8. Zero value

    s = prefix + "-08"
    insert_result(s, "0")
    check("Zero actual value", s)

    # 9. Blank value

    s = prefix + "-09"
    insert_result(s, "")
    check("Blank actual value", s)

    # 10. Missing result

    check("Missing result", prefix + "-10")

    # 11. Case-insensitive comparison

    s = prefix + "-CASE"
    insert_result(s, "61")
    check("Different letter case", s.lower())

    # 12. Trailing spaces

    s = prefix + "-SPACE"
    insert_result(s, "62")
    check("Trailing spaces", s + " ")

    # 13. Unicode collation

    s = prefix + "-CAFE"
    insert_result(s, "63")

    check(
        "Unicode accent equivalence",
        prefix + "-CAF\u00c9"
    )

    # 14. CA19-9 dictionary retrieval

    s = prefix + "-14"

    insert_result(
        s,
        "9.2",
        cross_percent="9.2"
    )

    check(
        "CA19-9 actual and cross percentage",
        s,
        as_dict=True
    )

    # 15. Draft result newer than submitted

    s = prefix + "-15"

    insert_result(
        s, "70",
        modified="2026-12-30 09:00:00"
    )

    insert_result(
        s, "99",
        status=0,
        modified="2026-12-30 11:00:00"
    )

    check("Newer draft versus submitted", s)

    # 16. Case-equivalent test name

    s = prefix + "-16"

    insert_result(
        s,
        "81",
        test_name="ca19-9"
    )

    check("Case-equivalent test name", s)

    print("\n===== EDGE CASE SUMMARY =====")
    print("Passed:", passed)
    print("Failed:", failed)
    print("Total:", passed + failed)

    frappe.db.rollback()

    remaining = frappe.db.count(
        "Test Result Entry",
        {"name": ["like", prefix + "%"]}
    )

    print("Synthetic records remaining:", remaining)

    assert remaining == 0

    print("Database rollback: PASS")

    assert failed == 0, "Edge-case discrepancy detected"

    print("FINAL RESULT: PASS")

finally:

    frappe.db.rollback()
    frappe.destroy()
