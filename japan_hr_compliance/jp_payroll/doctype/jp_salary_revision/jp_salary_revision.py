import frappe
from frappe import _
from frappe.model.document import Document

from japan_hr_compliance.jp_payroll import wage


class JPSalaryRevision(Document):
	def validate(self):
		if self.wage_table and frappe.db.get_value("JP Wage Table", self.wage_table, "company") != self.company:
			frappe.throw(_("別の会社の賃金テーブルは使えません"))
		seen = set()
		for r in self.employees:
			if r.employee in seen:
				frappe.throw(_("行 {0}：{1} が重なっています").format(r.idx, r.employee_name or r.employee))
			seen.add(r.employee)
			if self.wage_table and r.step_new and wage.wage_amount(self.wage_table, r.grade_new, r.step_new) is None:
				frappe.throw(_("行 {0}：賃金テーブルに等級 {1} の {2} 号俸がありません").format(r.idx, r.grade_new, r.step_new))
		wage.calculate(self)

	def before_submit(self):
		if not self.employees:
			frappe.throw(_("対象者がいません"))

	def on_submit(self):
		wage.apply_revision(self)

	def on_cancel(self):
		wage.cancel_revision(self)

	@frappe.whitelist()
	def get_employees(self):
		wage.collect_employees(self)
		return self.as_dict()
