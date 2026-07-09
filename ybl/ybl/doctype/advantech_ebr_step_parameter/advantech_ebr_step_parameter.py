# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

# import frappe
from frappe.model.document import Document


class AdvantechEBRStepParameter(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		ebr: DF.Link | None
		ebr_step_row_id: DF.Data | None
		entered_by: DF.Link | None
		entered_on: DF.Datetime | None
		is_mandatory: DF.Check
		numeric_value: DF.Float
		observation: DF.SmallText | None
		parameter_name: DF.Data | None
		parameter_type: DF.Literal["Text", "Number", "Select", "Date", "Time"]
		parameter_value: DF.Data | None
		select_options: DF.SmallText | None
		standard_operation: DF.Link | None
		step_name: DF.Data | None
		step_no: DF.Int
		unit: DF.Data | None
	# end: auto-generated types

	pass
