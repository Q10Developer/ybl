# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

# import frappe
from frappe.model.document import Document


class AdvantechEBR(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from erpnext.manufacturing.doctype.advantech_electronic_batch_step.advantech_electronic_batch_step import AdvantechElectronicBatchStep
		from frappe.types import DF

		amended_from: DF.Link | None
		batch_id: DF.Link | None
		current_active_step_no: DF.Int
		current_status: DF.Literal["Draft", "In Process", "Under Review", "Completed"]
		deviation_flag: DF.Check
		ebr_no: DF.Data | None
		final_review: DF.Check
		final_review_by: DF.Link | None
		planned_qty: DF.Float
		process_steps: DF.Table[AdvantechElectronicBatchStep]
		process_template: DF.Link | None
		process_version: DF.Data | None
		product_item: DF.Link
		source_lot: DF.Data | None
		source_type: DF.Literal["Pleural Effusion", "Ascites", "Cancer Fluid"]
		uom: DF.Link | None
	# end: auto-generated types

	pass
