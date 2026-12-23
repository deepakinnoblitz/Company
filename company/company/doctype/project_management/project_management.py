# Copyright (c) 2026, deepak and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import date_diff, flt, getdate, nowdate


class ProjectManagement(Document):
	def autoname(self):
		yy = nowdate()[2:4]
		self.name = make_autoname(f"PROJ-{yy}-.####", "", self)

	def validate(self):
		if self.project_start_date and self.delivery_due_date:
			days = date_diff(getdate(self.delivery_due_date), getdate(self.project_start_date))
			unit = getattr(self, "duration_unit", None) or "Months & Days"
			if days < 0:
				self.project_duration = "0 Hours" if unit == "Hours" else "0 Days"
			else:
				total_days = days + 1
				if unit == "Days":
					self.project_duration = f"{total_days} Day{'s' if total_days != 1 else ''}"
				elif unit == "Weeks":
					weeks = total_days // 7
					rem_days = total_days % 7
					parts = []
					if weeks > 0:
						parts.append(f"{weeks} Week{'s' if weeks != 1 else ''}")
					if rem_days > 0 or not parts:
						parts.append(f"{rem_days} Day{'s' if rem_days != 1 else ''}")
					self.project_duration = " ".join(parts)
				elif unit == "Hours":
					hours = total_days * 8
					self.project_duration = f"{hours} Hours"
				else:
					months = total_days // 30
					rem_days = total_days % 30
					parts = []
					if months > 0:
						parts.append(f"{months} Month{'s' if months != 1 else ''}")
					if rem_days > 0 or not parts:
						parts.append(f"{rem_days} Day{'s' if rem_days != 1 else ''}")
					self.project_duration = " ".join(parts)
		else:
			self.project_duration = ""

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
