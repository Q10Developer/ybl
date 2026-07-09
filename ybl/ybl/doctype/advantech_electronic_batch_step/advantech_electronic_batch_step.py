# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

# import frappe
from frappe.model.document import Document


class AdvantechElectronicBatchStep(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		completed_on: DF.Datetime | None
		inserted_after_step_no: DF.Int
		is_dynamic_step: DF.Check
		mandatory_qc: DF.Check
		parent: DF.Data
		parentfield: DF.Data
		parenttype: DF.Data
		return_to_step_no: DF.Int
		standard_operation: DF.Link | None
		started_by: DF.Link | None
		started_on: DF.Datetime | None
		status: DF.Literal["Pending", "Ready", "In Progress", "Completed", "Blocked", "Quarantined"]
		step_name: DF.Data | None
		step_no: DF.Int
		step_result: DF.Literal["Pass", "Fail", "On Hold"]
	# end: auto-generated types

	pass
