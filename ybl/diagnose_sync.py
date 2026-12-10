# # # # HOW TO USE (no pasting into the console needed)
# # # #   1. Save this file on the server as:   /home/frappe/frappe-bench/apps/ybl/ybl/diagnose_sync.py
# # # #      (the same folder as instrument_result_sync.py)
# # # #   2. In the bench folder run:
# # # #         bench --site <your-site> execute ybl.diagnose_sync.run
# # # #   3. After fixing the cause, replay the stored results:
# # # #         bench --site <your-site> execute ybl.diagnose_sync.resync_all
# # # #
# # # # run() only READS. Nothing is written until you run resync_all.
# # # # For ASTM results use the console:  from ybl.diagnose_sync import *;  diagnose_results("ASTM Listener Result")

# # # import frappe
# # # from collections import Counter, defaultdict

# # # from ybl import instrument_result_sync as s


# # # def diagnose_results(doctype="HL7 Result", pool_only=True):
# # #     if doctype == "HL7 Result":
# # #         id_field, machine_field = "sample_barcode", "instrument_serial"
# # #     else:
# # #         id_field, machine_field = "sample_id", "instrument_code"

# # #     filters = {id_field: ["like", "%POOL%"]} if pool_only else {}

# # #     rows = frappe.get_all(
# # #         doctype,
# # #         filters=filters,
# # #         fields=["name", id_field, machine_field, "test_code", "result_value", "creation"],
# # #         order_by="creation asc",
# # #     )

# # #     outcome = Counter()
# # #     detail = defaultdict(list)
# # #     unmapped = Counter()          # (machine, test code) pairs with no Instrumental Test Master
# # #     bad_values = Counter()

# # #     for r in rows:
# # #         identifier = str(r.get(id_field) or "").strip()
# # #         machine_id = r.get(machine_field)
# # #         test_code = str(r.get("test_code") or "").strip()

# # #         machine = s.resolve_machine(machine_id, None)

# # #         if not identifier:
# # #             key = "0  blank sample id"
# # #         elif not machine:
# # #             key = "1  machine not found in Machine (would log Unknown Machine)"
# # #         else:
# # #             tests = s.get_instrumental_tests(machine, test_code)

# # #             if not tests:
# # #                 key = "2  QUIET SKIP: no Instrumental Test Master mapped for this machine + test code"
# # #                 unmapped[(machine_id, test_code)] += 1
# # #             else:
# # #                 try:
# # #                     float(str(r.get("result_value")).strip())
# # #                     numeric = True
# # #                 except (TypeError, ValueError):
# # #                     numeric = False

# # #                 if not numeric:
# # #                     key = "3  QUIET SKIP: value is not a number"
# # #                     bad_values[str(r.get("result_value"))] += 1
# # #                 else:
# # #                     entries = s.find_entries(tests, identifier, s.is_pool_identifier(identifier))
# # #                     pending = [
# # #                         e for e in entries
# # #                         if e.docstatus == 0 and s._is_blank_value(e.value)
# # #                     ]

# # #                     if not entries:
# # #                         key = "4  no Test Result Entry found (would log Sample Not Matched)"
# # #                     elif not pending:
# # #                         key = "5  QUIET SKIP: entry exists but already has a value / is submitted"
# # #                     elif len(pending) > 1:
# # #                         key = "6  ambiguous: more than one pending entry (would log Ambiguous Match)"
# # #                     else:
# # #                         key = "7  WOULD BE WRITTEN NOW (the sync never ran for it, or ran before the entry existed)"

# # #         outcome[key] += 1
# # #         detail[key].append((r.name, identifier, machine_id, test_code, r.get("result_value")))

# # #     print(f"\n{len(rows)} {doctype} records checked\n")
# # #     for key in sorted(outcome):
# # #         print(f"{outcome[key]:6}  {key}")

# # #     if unmapped:
# # #         print("\nMachine + test code pairs with no mapping (category 2):")
# # #         for (machine_id, code), count in unmapped.most_common(20):
# # #             print(f"{count:6}  machine={machine_id!r}  test_code={code!r}")

# # #     if bad_values:
# # #         print("\nValues that are not numbers (category 3):")
# # #         for value, count in bad_values.most_common(10):
# # #             print(f"{count:6}  {value!r}")

# # #     print("\nCategories 1, 4 and 6 normally leave an Error Log. If they show up here without one,")
# # #     print("the sync never ran for those records.\n")

# # #     return detail


# # # def pending_pool_entries():
# # #     rows = frappe.db.sql(
# # #         """
# # #         SELECT test_name, COUNT(*) AS pending
# # #         FROM `tabTest Result Entry`
# # #         WHERE IFNULL(pool_no, '') != ''
# # #           AND docstatus = 0
# # #           AND (`value` IS NULL OR `value` = 0)
# # #         GROUP BY test_name
# # #         ORDER BY pending DESC
# # #         """,
# # #         as_dict=True,
# # #     )

# # #     print("\nPool entries still empty, by test:")
# # #     for r in rows:
# # #         print(f"{r.pending:6}  {r.test_name}")
# # #     print()

# # #     return rows


# # # def resync_all(doctype="HL7 Result", pool_only=True, commit_every=50):
# # #     """Replays the stored results through the sync. Safe to repeat: entries that already have a value are skipped."""

# # #     id_field = "sample_barcode" if doctype == "HL7 Result" else "sample_id"
# # #     filters = {id_field: ["like", "%POOL%"]} if pool_only else {}

# # #     names = frappe.get_all(doctype, filters=filters, pluck="name", order_by="creation asc")

# # #     for index, name in enumerate(names, start=1):
# # #         doc = frappe.get_doc(doctype, name)

# # #         if doctype == "HL7 Result":
# # #             s.sync_from_hl7_result(doc)
# # #         else:
# # #             s.sync_from_astm_listener_result(doc)

# # #         if index % commit_every == 0:
# # #             frappe.db.commit()

# # #     frappe.db.commit()
# # #     print(f"{len(names)} records replayed")


# # # def run():
# # #     """Entry point for:  bench --site <site> execute ybl.diagnose_sync.run"""
# # #     diagnose_results()
# # #     pending_pool_entries()


# # # HOW TO USE (read only, nothing is written)
# # #   1. Save this file on the server as:  /home/frappe/frappe-bench/apps/ybl/ybl/diagnose_retests.py
# # #   2. bench --site <your-site> console
# # #   3. Type these two short lines:
# # #         from ybl.diagnose_retests import pool_retests
# # #         pool_retests("<registration name>")        # for example pool_retests("00025")
# # #
# # # It repeats, step by step, the decisions make_sample_test_entry takes for every pool in the Pool Result table
# # # and prints the reason for each CEA / CA125 / other retest that would NOT be created.

# # import frappe

# # from ybl.ybl.doctype.sample_registration.sample_registration import (
# #     ops,
# #     to_float,
# #     id_individual_tests,
# #     get_invalid_sample_keys,
# #     _sample_key,
# # )

# # # column in the Pool Result table -> pool test name (same as the test_map in make_sample_test_entry)
# # TEST_MAP = {
# #     "cea_activity_roche": "CEA Pool",
# #     "ca_125_activity_roche": "CA125 Pool",
# #     "ca_72_4_activity_roche": "CA72-4 Pool",
# #     "hbsag_roche_pool": "HBSAGII Pool",
# #     "hiv_roche_pool": "AHIV Pool",
# #     "ahcv_roche_pool": "A HCV2 Pool",
# # }


# # def pool_retests(registration):
# #     doc = frappe.get_doc("Sample Registration", registration)

# #     print(f"\nRegistration {doc.name}: {len(doc.pool_result)} pool(s) in the Pool Result table")
# #     print(f"status={doc.status!r}  pool_entry_count={doc.pool_entry_count}  pool_completed={doc.pool_completed}  "
# #           f"pool_sample_count={doc.pool_sample_count}\n")

# #     if not doc.pool_result:
# #         print("The Pool Result table is empty. The retests are created only for pools listed there.")
# #         print("Check that all pool entries are submitted and that at least one pool test is out of cutoff.")
# #         return

# #     # Test Master facts, once per test
# #     print("Test Master settings used for the decision:")
# #     for pool_test in TEST_MAP.values():
# #         cutoff, condition = frappe.db.get_value("Test Master", pool_test, ["cutoff", "condition"]) or (None, None)
# #         retest = id_individual_tests.get(pool_test, pool_test)
# #         retest_exists = bool(frappe.db.exists("Test Master", retest))
# #         print(f"  {pool_test:14} cutoff={cutoff!r:12} condition={condition!r:6} "
# #               f"retest test = {retest!r} ({'exists' if retest_exists else 'DOES NOT EXIST in Test Master'})")
# #     print()

# #     invalid_keys = get_invalid_sample_keys(doc)

# #     for pool in doc.pool_result:
# #         row = next((r for r in doc.pool_details if r.pool_no == pool.pool_no), None)

# #         if not row:
# #             print(f"{pool.pool_no}: no matching row in Pool Details, so no retests are created for it")
# #             continue

# #         print(f"{pool.pool_no}  ({row.start_sample_id} to {row.end_sample_id})")

# #         for fieldname, pool_test in TEST_MAP.items():
# #             value = pool.get(fieldname)
# #             cutoff, condition = frappe.db.get_value("Test Master", pool_test, ["cutoff", "condition"]) or (None, None)
# #             retest = id_individual_tests.get(pool_test, pool_test)

# #             if not value:
# #                 reason = "SKIPPED: value is empty or 0"
# #             elif not cutoff or not condition:
# #                 reason = "SKIPPED: no cutoff or condition on this pool test in Test Master"
# #             else:
# #                 try:
# #                     positive = ops[condition](float(value), to_float(cutoff))
# #                 except Exception as error:
# #                     positive = None
# #                     reason = f"ERROR while comparing: {error}"

# #                 if positive is None:
# #                     pass
# #                 elif not positive:
# #                     reason = f"SKIPPED: {value} {condition} {cutoff} is not true (not out of cutoff)"
# #                 elif not frappe.db.exists("Test Master", retest):
# #                     reason = f"WOULD FAIL: Test Master {retest!r} does not exist"
# #                 else:
# #                     existing = frappe.db.count("Test Result Entry", {
# #                         "sample_registartion": doc.name,
# #                         "test_name": retest,
# #                         "sample_id": ["!=", ""],
# #                     })
# #                     reason = f"OK, retests of {retest!r} are created ({existing} such entries exist already)"

# #             print(f"    {pool_test:14} value={value!r:10} -> {reason}")
# #         print()


# import frappe
# from collections import Counter
 
# from ybl import instrument_result_sync as s
# from ybl.ybl.doctype.sample_registration.sample_registration import (
#     ops,
#     to_float,
#     get_invalid_sample_keys,
#     _sample_key,
# )
 
# CA_15_3 = "CA15-3 2"
# CA_19_9 = "CA19-9"
 
# _cutoffs = {}
 
 
# def _positive(test_name, actual_value):
#     """True = out of cutoff (positive), False = within cutoff, None = cannot be judged."""
 
#     if actual_value in (None, ""):
#         return None
 
#     if test_name not in _cutoffs:
#         _cutoffs[test_name] = frappe.db.get_value(
#             "Test Master", test_name, ["cutoff", "condition"]
#         ) or (None, None)
 
#     cutoff, condition = _cutoffs[test_name]
 
#     if not cutoff or not condition:
#         return None
 
#     return bool(ops[condition](float(actual_value), to_float(cutoff)))
 
 
# def _close(a, b):
#     try:
#         return abs(float(a) - float(b)) <= max(0.011, abs(float(b)) * 1e-6)
#     except (TypeError, ValueError):
#         return False
 
 
# class _Report:
#     def __init__(self):
#         self.problems = 0
 
#     def line(self, text):
#         print(text)
 
#     def check(self, title, items):
#         items = sorted(set(items))
 
#         if not items:
#             print(f"  OK     {title}")
#             return
 
#         self.problems += 1
#         shown = ", ".join(str(i) for i in items[:30])
 
#         if len(items) > 30:
#             shown += f" ... and {len(items) - 30} more"
 
#         print(f"  CHECK  {title}: {len(items)}")
#         print(f"         {shown}")
 
#     def compare(self, title, expected, actual):
#         self.check(f"{title}: expected but missing", set(expected) - set(actual))
#         self.check(f"{title}: present but not expected", set(actual) - set(expected))
 
 
# def check_ca19_9(registration):
#     _cutoffs.clear()
#     report = _Report()
 
#     doc = frappe.get_doc("Sample Registration", registration)
#     invalid_keys = get_invalid_sample_keys(doc)
 
#     entries_15_3 = frappe.get_all(
#         "Test Result Entry",
#         filters={"sample_registartion": registration, "test_name": CA_15_3, "docstatus": ["<", 2]},
#         fields=["name", "sample_id", "actual_value", "docstatus"],
#     )
 
#     retests = frappe.get_all(
#         "Test Result Entry",
#         filters={
#             "sample_registartion": registration,
#             "dilution": ["!=", ""],
#             "sample_id": ["!=", ""],
#             "docstatus": ["<", 2],
#         },
#         fields=["name", "sample_id", "test_name", "actual_value", "docstatus"],
#     )
 
#     ca19 = frappe.get_all(
#         "Test Result Entry",
#         filters={"sample_registartion": registration, "test_name": CA_19_9, "docstatus": ["<", 2]},
#         fields=["name", "sample_id", "dilution", "value", "actual_value", "cross_percent", "docstatus"],
#     )
 
#     # ---------------- what SHOULD exist ----------------
#     positive_15_3 = {
#         e.sample_id for e in entries_15_3
#         if e.docstatus == 1 and _positive(CA_15_3, e.actual_value) is True
#     }
 
#     positive_retests = set()
#     for e in retests:
#         if e.docstatus == 1 and _positive(e.test_name, e.actual_value) is True:
#             positive_retests.add(e.sample_id)
 
#     expected = positive_15_3 | positive_retests
#     actual_samples = [e.sample_id for e in ca19]
 
#     pending_15_3 = sum(1 for e in entries_15_3 if e.docstatus != 1)
#     pending_retests = sum(1 for e in retests if e.docstatus != 1)
 
#     print(f"\nCA 19-9 check for registration {registration}\n")
#     print(f"  CA 15-3 entries            : {len(entries_15_3)}  (submitted positive: {len(positive_15_3)}, not submitted: {pending_15_3})")
#     print(f"  Retests of positive pools  : {len(retests)}  (samples positive: {len(positive_retests)}, not submitted: {pending_retests})")
#     print(f"  CA 19-9 expected samples   : {len(expected)}")
#     print(f"  CA 19-9 entries that exist : {len(ca19)}\n")
 
#     if pending_15_3 or pending_retests:
#         print("  NOTE   Some CA 15-3 / retest entries are not submitted yet, so the expected list may still grow.\n")
 
#     # ---------------- 1. existence ----------------
#     print("1. Which samples have a CA 19-9 entry")
#     report.compare("CA 19-9 entries", expected, actual_samples)
 
#     counts = Counter(actual_samples)
#     report.check("samples with more than one CA 19-9 entry", [s_id for s_id, c in counts.items() if c > 1])
#     report.check("CA 19-9 entries for samples marked invalid", [s_id for s_id in counts if _sample_key(s_id) in invalid_keys])
#     report.check("CA 19-9 entries that carry a dilution (stage marker, should be empty)", [e.sample_id for e in ca19 if e.dilution])
 
#     # ---------------- 2. tables of the registration ----------------
#     print("\n2. Tables in the registration")
#     report.compare("CA 15-3 result table vs positive CA 15-3 entries", positive_15_3, [r.sample_id for r in doc.ca_15_3_result if r.sample_id])
#     report.compare("Individual Pool Sample Result table vs positive retests", positive_retests, [r.sample_id for r in doc.pool_sample_result if r.sample_id])
#     report.compare("Sample IDs for CA 19-9 table vs CA 19-9 entries", set(actual_samples), [r.sample_id for r in doc.sample_id_list if r.sample_id])
 
#     # ---------------- 3. counters ----------------
#     print("\n3. Counters")
#     submitted = sum(1 for e in ca19 if e.docstatus == 1)
 
#     for title, shown, real in (
#         ("ca_19_9_count (entries created)", doc.ca_19_9_count or 0, len(ca19)),
#         ("ca_19_9_completed (entries submitted)", doc.ca_19_9_completed or 0, submitted),
#     ):
#         if shown == real:
#             print(f"  OK     {title}: {shown}")
#         else:
#             report.problems += 1
#             print(f"  CHECK  {title}: shows {shown}, real number is {real}")
 
#     # ---------------- 4. values ----------------
#     print("\n4. Calculated values of the filled entries")
#     not_filled, wrong = 0, []
 
#     for e in ca19:
#         try:
#             value = float(e.value)
#         except (TypeError, ValueError):
#             value = 0
 
#         if not value:
#             not_filled += 1
#             continue
 
#         entry = frappe._dict(
#             test_name=CA_19_9,
#             sample_registartion=registration,
#             sample_id=e.sample_id or "",
#             dilution=e.dilution or "",
#         )
 
#         expected_actual, expected_cross = s.compute_actual_value(entry, value)
 
#         if expected_actual is None:
#             wrong.append(f"{e.sample_id}: no dilution factor for CA19-9 in the dilution table")
#             continue
 
#         if not _close(e.actual_value, expected_actual):
#             wrong.append(f"{e.sample_id}: actual_value {e.actual_value} but value x factor = {round(expected_actual, 4)}")
 
#         if expected_cross is not None and not _close(e.cross_percent, expected_cross):
#             wrong.append(f"{e.sample_id}: cross_percent {e.cross_percent} but should be {round(expected_cross, 4)}")
 
#     print(f"  {len(ca19) - not_filled} filled, {not_filled} still empty")
#     report.check("wrong calculated values", wrong)
 
#     print()
 
#     if report.problems:
#         print(f"RESULT: {report.problems} point(s) to check, see the CHECK lines above.\n")
#     else:
#         print("RESULT: no problems found.\n")

# HOW TO USE (read only, nothing is written)
#   1. Save this file on the server as:  /home/frappe/frappe-bench/apps/ybl/ybl/diagnose_registration.py
#   2. From the bench folder run:
#         bench --site <your-site> execute ybl.diagnose_registration.check --args "['00036']"
#
# It answers, in order:
#   - is the registration in the right state for the automatic steps (status, counters)?
#   - are all pool entries really submitted WITH an actual value? (one entry without it blocks the whole stage)
#   - would any pool be out of cutoff? (if none, an empty Pool Result table is correct and no retests are made)
#   - were the retest entries created and submitted?
#   - did anything fail (Error Log, lock timeouts, bulk submit failures)?

import frappe
from collections import Counter

from ybl.ybl.doctype.sample_registration.sample_registration import ops, to_float

POOL_TESTS = ["CEA Pool", "CA125 Pool", "CA72-4 Pool", "HBSAGII Pool", "AHIV Pool", "A HCV2 Pool"]


def _line(title):
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)


def check(name):
    doc = frappe.get_doc("Sample Registration", name)

    # ------------------------------------------------------------------
    _line("1. REGISTRATION STATE")
    for field in (
        "status", "ready_to_test", "waiting_status", "count",
        "pool_entry_count", "pool_completed",
        "pool_sample_count", "pool_sample_completed",
        "ca_19_9_count", "ca_19_9_completed",
    ):
        print(f"  {field:24} = {doc.get(field)!r}")

    print()
    for table in ("pool_details", "pool_result", "pool_sample_result", "ca_15_3_result", "sample_id_list", "ca_19_9_test_result"):
        print(f"  rows in {table:22} = {len(doc.get(table) or [])}")

    if doc.status != "Received":
        print("\n  !! status is not 'Received': the browser never starts the automatic steps for this registration.")

    # ------------------------------------------------------------------
    _line("2. POOL ENTRIES (the pool stage)")
    pool_entries = frappe.get_all(
        "Test Result Entry",
        filters={"sample_registartion": name, "pool_no": ["!=", ""]},
        fields=["name", "pool_no", "test_name", "docstatus", "value", "actual_value"],
    )

    print(f"  total pool entries            : {len(pool_entries)}   (pool_entry_count says {doc.pool_entry_count})")
    print(f"  by docstatus (0 draft,1 sub.) : {dict(Counter(e.docstatus for e in pool_entries))}")
    print(f"  by test                       : {dict(Counter(e.test_name for e in pool_entries))}")

    not_submitted = [e for e in pool_entries if e.docstatus != 1]
    no_actual = [e for e in pool_entries if e.docstatus == 1 and not e.actual_value]
    submitted_ok = [e for e in pool_entries if e.docstatus == 1 and e.actual_value]

    print(f"  submitted with an actual value: {len(submitted_ok)}   <- must equal pool_completed ({doc.pool_completed})")
    print(f"  NOT submitted                 : {len(not_submitted)}")
    print(f"  submitted but actual_value empty/0 : {len(no_actual)}")

    if not_submitted or no_actual:
        print("  !! the pool stage stays 'in process' while any of these exist:")
        for e in (not_submitted + no_actual)[:15]:
            print(f"     {e.name}  pool={e.pool_no}  test={e.test_name}  docstatus={e.docstatus}  value={e.value!r}  actual={e.actual_value!r}")

    if len(submitted_ok) != cint(doc.pool_completed):
        print("  !! submitted entries and pool_completed differ: the counter was not updated for every submit.")

    # ------------------------------------------------------------------
    _line("3. WOULD ANY POOL BE OUT OF CUTOFF?")
    limits = {}
    for test in POOL_TESTS:
        cutoff, condition = frappe.db.get_value("Test Master", test, ["cutoff", "condition"]) or (None, None)
        print(f"  {test:14} cutoff={cutoff!r:12} condition={condition!r}")
        if cutoff not in (None, "") and condition in ops:
            limits[test] = (to_float(cutoff), ops[condition])

    positive_pools = set()
    for e in submitted_ok:
        limit = limits.get(e.test_name)
        if limit and limit[1](float(e.actual_value), limit[0]):
            positive_pools.add(e.pool_no)

    print(f"\n  pools out of cutoff on at least one test: {len(positive_pools)} of {len(set(e.pool_no for e in pool_entries))}")
    print(f"  pools now in the Pool Result table      : {len(doc.pool_result or [])}")

    if not positive_pools:
        print("  -> no pool is out of cutoff, so an empty Pool Result table and no retests is the CORRECT result.")
    if any(t not in limits for t in POOL_TESTS):
        print("  !! a pool test without cutoff/condition is never counted as positive. Fix it in Test Master.")

    # ------------------------------------------------------------------
    _line("4. RETEST ENTRIES (individual pool samples)")
    retests = frappe.get_all(
        "Test Result Entry",
        filters={"sample_registartion": name, "dilution": ["!=", ""], "sample_id": ["!=", ""]},
        fields=["name", "test_name", "docstatus", "actual_value"],
    )

    print(f"  retest entries                : {len(retests)}   (pool_sample_count says {doc.pool_sample_count})")
    print(f"  by test                       : {dict(Counter(e.test_name for e in retests))}")
    print(f"  by docstatus                  : {dict(Counter(e.docstatus for e in retests))}")

    if positive_pools and not retests:
        print("  -> positive pools exist but no retest entry was created: the pool stage did not run or failed.")
        print("     Run it by hand (see the commands in the reply) and read the result it returns.")

    # ------------------------------------------------------------------
    _line("5. ERRORS SINCE THE REGISTRATION WAS CREATED")
    errors = frappe.get_all(
        "Error Log",
        filters={"creation": [">=", doc.creation]},
        fields=["name", "method", "creation"],
        order_by="creation desc",
        limit=200,
    )

    print("  by title:", dict(Counter((e.method or "")[:60] for e in errors)))

    for e in errors[:8]:
        print(f"     {e.creation}  {e.name}  {(e.method or '')[:70]}")

    print("\n  Look for: 'Bulk action failed' (a submit failed), 'Lock wait timeout', 'Instrument Result ...'.")
    print("  Open one in Desk:  /app/error-log/<name>\n")


def cint(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0