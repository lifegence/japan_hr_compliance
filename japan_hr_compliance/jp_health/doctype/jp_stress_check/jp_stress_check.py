import frappe
from frappe import _
from frappe.model.document import Document

from japan_hr_compliance.jp_health.common import workplace_of


class JPStressCheck(Document):
	def validate(self):
		if not self.workplace:
			self.workplace = workplace_of(self.employee, self.taken_on or frappe.utils.today())
		if frappe.db.exists("JP Stress Check", {"employee": self.employee, "fiscal_year": self.fiscal_year, "name": ("!=", self.name)}):
			frappe.throw(_("{0} 年度のストレスチェックの記録は、この従業員について既にあります").format(self.fiscal_year))
		if self.interview_on and not self.interview_requested_on:
			frappe.throw(_("面接指導は本人の申出を受けて行います。申し出た日を入れてください（労働安全衛生法 66 条の 10 第 3 項）"))
