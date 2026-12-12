import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from japan_hr_compliance.jp_withholding.resident_tax import fiscal_months


class JPResidentTax(Document):
	def validate(self):
		if cint(self.fiscal_year) < 2000:
			frappe.throw(_("年度を西暦で入れてください（例：2026）。"))
		months = fiscal_months(self.fiscal_year)
		if not self.months:
			if not flt(self.first_month_amount) and not flt(self.monthly_amount):
				frappe.throw(_("6 月分・7 月分以降の税額か、月ごとの徴収額を入れてください。"))
			for i, month in enumerate(months):
				self.append("months", {"month": month, "amount": self.first_month_amount if i == 0 else self.monthly_amount})
		seen = set()
		for row in self.months:
			if row.month not in months:
				frappe.throw(_("{0} 行目：月は {1}〜{2} の YYYY-MM で入れてください。").format(row.idx, months[0], months[-1]))
			if row.month in seen:
				frappe.throw(_("{0} 行目：{1} が重複しています。").format(row.idx, row.month))
			seen.add(row.month)
		self.months.sort(key=lambda r: r.month)
		for i, row in enumerate(self.months, 1):
			row.idx = i
		total = sum(flt(r.amount) for r in self.months)
		if abs(total - flt(self.annual_amount)) >= 1:
			frappe.msgprint(_("月ごとの徴収額の合計（{0} 円）が年税額（{1} 円）と一致しません。").format(
				f"{total:,.0f}", f"{flt(self.annual_amount):,.0f}"), indicator="orange", alert=True)
