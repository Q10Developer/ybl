# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

# import frappe
from frappe.model.document import Document


class AdvantechProcessTemplate(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from erpnext.manufacturing.doctype.advantech_process_template_step.advantech_process_template_step import AdvantechProcessTemplateStep
		from frappe.types import DF

		amended_from: DF.Link | None
		default_routing: DF.Link | None
		description: DF.SmallText | None
		is_active: DF.Check
		item: DF.Link
		process_steps: DF.Table[AdvantechProcessTemplateStep]
		process_version: DF.Data | None
		template_name: DF.Data
	# end: auto-generated types

	pass
