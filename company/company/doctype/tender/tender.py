# Copyright (c) 2026, deepak and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class Tender(Document):
	def validate(self):
		terminal_stages = {"Won", "Lost", "Disqualified"}
		if self.stage in terminal_stages and self.status != self.stage:
			self.status = self.stage
		elif self.status in terminal_stages and self.stage != self.status:
			self.stage = self.status

		if (self.status == "Disqualified" or self.stage == "Disqualified") and not (
			self.disqualification_reason or ""
		).strip():
			frappe.throw("Please enter Disqualification Reason when status is Disqualified.")
