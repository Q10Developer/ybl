import frappe
import json
import time
import inspect
import os
import types

from pathlib import Path
from collections import Counter
from unittest.mock import patch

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
        sample_registration as optimized
    )

    source = Path(inspect.getfile(optimized))

    assert os.path.realpath(source).startswith(
        str(VAL / "apps/ybl") + "/"
    )

    backup = Path(
        str(source) + ".before-summary-optimization"
    )

    assert backup.exists()

    original = types.ModuleType(
        "original_summary_validation"
    )

    original.__file__ = str(backup)
    original.__package__ = optimized.__package__

    exec(
        compile(
            backup.read_text(),
            str(backup),
            "exec"
        ),
        original.__dict__
    )

    frappe.set_user("Administrator")

    ignored = {
        "name",
        "creation",
        "modified",
        "modified_by",
        "owner",
        "__islocal",
        "date_of_result_release",
        "time_of_result_release"
    }

    def extract(rows):

        return json.loads(json.dumps([
            {
                k: v
                for k, v in row.as_dict().items()
                if k not in ignored
            }
            for row in rows
        ], default=str))

    def execute_api(module, reg):

        frappe.db.rollback()

        counter = [0]
        original_sql = frappe.db.sql

        def counted_sql(*args, **kwargs):
            counter[0] += 1
            return original_sql(*args, **kwargs)

        start = time.perf_counter()

        with patch.object(
            frappe.db, "sql", counted_sql
        ):
            response = module.build_final_summary_tables(reg)

        elapsed = time.perf_counter() - start

        assert response[0] is True, response

        saved = frappe.get_doc(
            "Sample Registration", reg
        )

        result = {
            "individual": extract(
                saved.cancer_fluid_result
            ),
            "pool": extract(
                saved.cf_pool_result
            ),
            "queries": counter[0],
            "seconds": elapsed
        }

        frappe.db.rollback()

        return result

    total_old_queries = 0
    total_new_queries = 0
    total_old_seconds = 0
    total_new_seconds = 0
    total_rows = 0
    total_fields = 0
    passed = True

    for reg in (
        "00009", "00037", "00035", "00044"
    ):

        print("\n===== REGISTRATION", reg, "=====")

        before = execute_api(original, reg)
        after = execute_api(optimized, reg)

        for table in ("individual", "pool"):

            old = before[table]
            new = after[table]

            match = old == new

            passed = passed and match

            total_rows += len(old)
            total_fields += sum(len(r) for r in old)

            print(
                table,
                "PASS" if match else "FAIL",
                len(old), "->", len(new)
            )

            if not match:

                differences = Counter()

                for a, b in zip(old, new):

                    for field in set(a) | set(b):

                        if (
                            field not in a
                            or field not in b
                            or a[field] != b[field]
                        ):
                            differences[field] += 1

                print(
                    "Changed fields:",
                    dict(differences)
                )

        total_old_queries += before["queries"]
        total_new_queries += after["queries"]

        total_old_seconds += before["seconds"]
        total_new_seconds += after["seconds"]

        print(
            "Complete API SQL calls:",
            before["queries"],
            "->",
            after["queries"]
        )

        print(
            "Complete API seconds:",
            round(before["seconds"], 3),
            "->",
            round(after["seconds"], 3)
        )

        print("Transaction rollback requested")

    print("\n===== COMPLETE API REGRESSION =====")

    print("Total rows compared:", total_rows)
    print("Total fields compared:", total_fields)

    print(
        "Total SQL calls:",
        total_old_queries,
        "->",
        total_new_queries
    )

    print(
        "Total seconds:",
        round(total_old_seconds, 3),
        "->",
        round(total_new_seconds, 3)
    )

    print(
        "SQL reduction:",
        round(
            100 * (
                1 - total_new_queries / total_old_queries
            ), 2
        ),
        "%"
    )

    if total_new_seconds:
        print(
            "Speed improvement:",
            round(
                total_old_seconds / total_new_seconds, 2
            ),
            "x"
        )

    print("RESULT:", "PASS" if passed else "FAIL")

    assert passed

finally:

    frappe.db.rollback()
    frappe.destroy()
