import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class JPPayrollSettings(Document):
	def validate(self):
		# 労基法 第37条・割増賃金令の下限
		for field, minimum, label in (("rate_overtime", 25, "時間外労働"), ("rate_over60", 50, "月 60 時間を超える時間外労働"),
				("rate_holiday", 35, "法定休日労働"), ("rate_night", 25, "深夜労働")):
			if flt(self.get(field)) < minimum:
				frappe.throw(_("{0}の割増率は {1}% 以上にしてください（労働基準法 第37条）。").format(label, minimum))


def get_settings(company):
	if company and frappe.db.exists("JP Payroll Settings", company):
		return frappe.get_cached_doc("JP Payroll Settings", company)
	return None
