"""勤怠の月次集計と締め。下書きの間は保存のたびに勤怠から集計し直し、提出で締めを確定する。"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from japan_hr_compliance.jp_attendance import summary


class JPAttendanceSummary(Document):
	def validate(self):
		self.month = summary.month_bounds(self.month)[0]
		dup = frappe.db.get_value(summary.SUMMARY, {"employee": self.employee, "month": self.month, "docstatus": ("<", 2),
			"name": ("!=", self.name)}, "name")
		if dup:
			frappe.throw(_("{0} の {1} の月次集計はすでにあります：{2}").format(self.employee, getdate(self.month).strftime("%Y-%m"), dup))
		self.refresh_values()

	def refresh_values(self):
		values = summary.build(self.employee, self.month)
		days = values.pop("days")
		self.update(values)
		self.set("days", [dict(r) for r in days])

	def before_submit(self):
		self.refresh_values()
		if self.missing_punch_days and not self.missing_punch_confirmed:
			days = ", ".join(str(r.date) for r in self.days if r.note)
			frappe.throw(_("未打刻の日があります（{0}）。打刻を直すか、確認したうえで「未打刻を確認した」を入れてください。").format(days))
		later = frappe.db.get_value(summary.SUMMARY, {"employee": self.employee, "docstatus": 1, "month": (">", self.month)}, "name")
		if later:
			frappe.throw(_("後の月の締め（{0}）が確定済みです。").format(later))

	def before_cancel(self):
		later = frappe.db.get_value(summary.SUMMARY, {"employee": self.employee, "docstatus": 1, "month": (">", self.month)}, "name")
		if later:
			frappe.throw(_("後の月の締め（{0}）を先に取り消してください。").format(later))
		slip = frappe.db.get_value("Salary Slip", {"employee": self.employee, "docstatus": 1,
			"jp_attendance_summary": ("like", f"%{self.name}%")}, "name")
		if slip:
			frappe.throw(_("この集計を使った給与明細 {0} が確定済みです。給与明細を先に取り消してください。").format(slip))
