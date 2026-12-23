# Copyright (c) 2026, deepak and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import flt, nowdate


class ProjectManagement(Document):
	def autoname(self):
		yy = nowdate()[2:4]
		self.name = make_autoname(f"PROJ-{yy}-.####", "", self)
	def validate(self):
		if self.name and frappe.db.exists("Project Management", self.name):
			tasks = frappe.get_all(
				"Task Manager",
				filters={"project": self.name},
				fields=["weightage", "parent_task"],
			)
			self.total_weightage = sum(
				flt(t.weightage) for t in tasks if not t.parent_task
			)
		else:
			self.total_weightage = 0

	def on_trash(self):
		task_count = frappe.db.count("Task Manager", {"project": self.name})
		if task_count:
			frappe.throw(
				f"Cannot delete Project '{self.project_name}' because it has {task_count} linked task(s). Please delete the tasks first."
			)
