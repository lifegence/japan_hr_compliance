import frappe
from frappe import _
from frappe.model.document import Document


class JPRetirementAllowanceRule(Document):
	def validate(self):
		if self.method == "ポイント制" and not self.point_rates:
			frappe.throw(_("等級ごとのポイントを入れてください"))
		if self.method == "勤続年数制" and not self.service_rates:
			frappe.throw(_("勤続年数ごとの支給率を入れてください"))
		grades = [r.grade for r in self.point_rates]
		if len(grades) != len(set(grades)):
			frappe.throw(_("等級ごとのポイントに、同じ等級が重なっています"))
		for r in self.reason_rates:
			if not 0 <= (r.percent or 0) <= 100:
				frappe.throw(_("行 {0}：支給割合は 0〜100% にしてください").format(r.idx))
