from frappe.model.document import Document

from japan_hr_compliance.jp_payroll import retirement


class JPRetirementAllowance(Document):
	def validate(self):
		retirement.calculate(self)
