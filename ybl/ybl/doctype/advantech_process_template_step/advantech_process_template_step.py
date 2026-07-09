# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

# import frappe
from frappe.model.document import Document


class AdvantechProcessTemplateStep(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		insert_extra_step: DF.Check
		inserted_step_type: DF.Literal["Additional Dialysis", "None"]
		is_active: DF.Check
		mandatory_qc: DF.Check
		notes: DF.SmallText | None
		parent: DF.Data
		parentfield: DF.Data
		parenttype: DF.Data
		return_sequence_no: DF.Int
		sequence_number: DF.Int
		standard_operation: DF.Link | None
		step_code: DF.Data | None
		step_name: DF.Data
		step_no: DF.Int
		workstation: DF.Link | None
	# end: auto-generated types

	pass
