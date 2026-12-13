import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, today

from japan_hr_compliance.jp_health.common import CHECKUP_ITEMS, DONE, workplace_of


class JPHealthCheckup(Document):
	def validate(self):
		on = self.checkup_date or self.scheduled_date or today()
		if not self.workplace:
			self.workplace = workplace_of(self.employee, on)
		if self.status == DONE:
			if getdate(self.checkup_date) > getdate(today()):
				frappe.throw(_("健診年月日に先の日付は入れられません"))
			for fn, label in CHECKUP_ITEMS:
				if self.get(f"{fn}_finding") and not self.get(f"{fn}_done"):
					frappe.throw(_("{0}：実施していない項目に所見は付けられません").format(label))
			self.any_finding = int(any(self.get(f"{fn}_finding") for fn, _l in CHECKUP_ITEMS))
			if self.any_finding and not self.judgment:
				frappe.msgprint(_("所見があります。総合判定と医師の意見（就業上の措置）を記録してください"), indicator="orange", alert=True)
		else:
			self.any_finding = 0
