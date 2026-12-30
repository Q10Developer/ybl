import frappe
import time
import json
import inspect
import os

from pathlib import Path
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
        str(VAL / "mariadb/data")
    )

    from ybl.ybl.doctype.sample_registration import (
        sample_registration as sr
    )

    source = inspect.getfile(sr)

    assert os.path.realpath(source).startswith(
        str(VAL / "apps/ybl") + "/"
    )

    print("Database:", target)
    print("Source:", source)

    registrations = [
        "00009", "00037", "00035", "00044"
    ]

    output = {}

    def benchmark(function, doc):
        counter = [0]
        original_sql = frappe.db.sql

        def counted_sql(*args, **kwargs):
            counter[0] += 1
            return original_sql(*args, **kwargs)

        start = time.perf_counter()

        with patch.object(
            frappe.db, "sql", counted_sql
        ):
            function(doc)

        elapsed = time.perf_counter() - start

        return round(elapsed, 3), counter[0]

    def extract_rows(rows):
        ignored = {
            "name", "creation", "modified",
            "modified_by", "owner",
            "date_of_result_release",
            "time_of_result_release"
        }

        return [
            {
                k: v
                for k, v in row.as_dict().items()
                if k not in ignored
            }
            for row in rows
        ]

    for registration in registrations:

        doc = frappe.get_doc(
            "Sample Registration", registration
        )

        print("\n===== REGISTRATION", registration, "=====")

        individual_time, individual_queries = benchmark(
            sr.build_cancer_fluid_result, doc
        )

        pool_time, pool_queries = benchmark(
            sr.build_cf_pool_result, doc
        )

        output[registration] = {
            "individual_rows": extract_rows(
                doc.cancer_fluid_result
            ),
            "pool_rows": extract_rows(
                doc.cf_pool_result
            ),
            "metrics": {
                "individual_seconds": individual_time,
                "individual_queries": individual_queries,
                "pool_seconds": pool_time,
                "pool_queries": pool_queries
            }
        }

        print("Individual rows:", len(doc.cancer_fluid_result))
        print("Individual seconds:", individual_time)
        print("Individual SQL calls:", individual_queries)

        print("Pool rows:", len(doc.cf_pool_result))
        print("Pool seconds:", pool_time)
        print("Pool SQL calls:", pool_queries)

        print(
            "TOTAL SECONDS:",
            round(individual_time + pool_time, 3)
        )

        print(
            "TOTAL SQL CALLS:",
            individual_queries + pool_queries
        )

        frappe.db.rollback()

    os.umask(0o077)

    destination = VAL / "summary-integrated.json"

    destination.write_text(
        json.dumps(output, default=str, indent=2)
    )

    print("\nBaseline saved:", destination)
    print("===== BENCHMARK COMPLETED =====")

finally:
    frappe.db.rollback()
    frappe.destroy()
