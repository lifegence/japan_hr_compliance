import frappe
from frappe.model.document import Document

from japan_hr_compliance.jp_payroll import wage


class JPWageTable(Document):
	def validate(self):
		wage.validate_table(self)

	@frappe.whitelist()
	def make_steps(self):
		wage.generate_steps(self)
		return self.as_dict()
