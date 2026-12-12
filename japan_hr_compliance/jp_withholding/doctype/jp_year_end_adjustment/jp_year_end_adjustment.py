import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from japan_hr_compliance.jp_withholding import year_end


class JPYearEndAdjustment(Document):
	def validate(self):
		if cint(self.year) < 2000:
			frappe.throw(_("年分を西暦で入れてください（例：2026）。"))
		dup = frappe.db.exists(year_end.DOCTYPE, {"employee": self.employee, "year": self.year, "docstatus": 1,
			"name": ("!=", self.name)})
		if dup:
			frappe.throw(_("{0} 年分の年末調整は既にあります（{1}）。").format(self.year, dup))
		if self.is_new() and not self.is_officer:
			from japan_hr_compliance.jp_social_insurance.employee_data import officer_type

			self.is_officer = 1 if officer_type(self.employee) else 0
		if not self.family and not cint(self.no_adjustment):
			year_end.load_family(self)
		year_end.compute(self)
		if self.docstatus == 0:
			self.status = year_end.STATUS_DRAFT

	def on_submit(self):
		self.db_set("status", year_end.STATUS_SETTLED if cint(self.no_adjustment) else year_end.STATUS_PENDING)
		year_end.refresh_target(self)

	def before_cancel(self):
		if self.target_slip and frappe.db.get_value("Salary Slip", self.target_slip, "docstatus") == 1:
			frappe.throw(_("精算した給与明細 {0} が確定しています。先に明細を取り消してください。").format(self.target_slip))

	def on_cancel(self):
		self.db_set("status", year_end.STATUS_CANCELLED)
		year_end.refresh_target(self)


@frappe.whitelist()
def reload_family(name):
	doc = frappe.get_doc(year_end.DOCTYPE, name)
	doc.check_permission("write")
	doc.set("family", [])
	year_end.load_family(doc)
	doc.save()
	return doc.name
