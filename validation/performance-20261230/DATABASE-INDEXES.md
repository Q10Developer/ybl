# Production Database Indexes

Four indexes were created online on 2026-12-30.

Test Result Entry:
- idx_sample_test_status (sample_id, test_name, docstatus)
- idx_test_status_pool (test_name, docstatus, pool_no)

HL7 Listener Result:
- idx_barcode_test (sample_barcode, test_code)

ASTM Listener Result:
- idx_sample_test (sample_id, test_code)

These indexes are already present in production.

Do not recreate them blindly.

An idempotent migration patch must be separately
implemented and validated before inclusion in patches.txt.
