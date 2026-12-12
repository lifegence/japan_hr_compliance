"""時間外労働・休日労働に関する協定（36 協定）。上限が法定の範囲内かを確かめて登録する。"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, add_years, flt, getdate

from japan_hr_compliance.jp_attendance import calc

WEEKDAYS = ("月曜", "火曜", "水曜", "木曜", "金曜", "土曜", "日曜")


class JPOvertimeAgreement(Document):
	def validate(self):
		start, end = getdate(self.valid_from), getdate(self.valid_to)
		if end < start:
			frappe.throw(_("有効期間の終了日は開始日より後にしてください。"))
		if end > add_days(add_years(start, 1), -1):
			frappe.throw(_("36 協定の対象期間は 1 年間です。終了日は {0} までにしてください。").format(add_days(add_years(start, 1), -1)))
		monthly, annual = (42, 320) if self.variable_hours else (45, 360)
		if flt(self.monthly_limit) <= 0 or flt(self.monthly_limit) > monthly:
			frappe.throw(_("時間外労働の上限（月）は {0} 時間以内にしてください。").format(monthly))
		if flt(self.annual_limit) <= 0 or flt(self.annual_limit) > annual:
			frappe.throw(_("時間外労働の上限（年）は {0} 時間以内にしてください。").format(annual))
		if self.special_clause:
			if not 0 < flt(self.special_monthly_limit) < calc.MONTHLY_TOTAL_LIMIT:
				frappe.throw(_("特別条項の時間外＋休日労働の上限（月）は 100 時間未満にしてください。"))
			if flt(self.special_monthly_limit) <= flt(self.monthly_limit):
				frappe.throw(_("特別条項の上限（月）は、月の限度時間（{0} 時間）より大きくしてください。").format(self.monthly_limit))
			if not flt(self.annual_limit) <= flt(self.special_annual_limit) <= calc.SPECIAL_ANNUAL_MAX:
				frappe.throw(_("特別条項の時間外労働の上限（年）は、{0} 時間以上 720 時間以内にしてください。").format(self.annual_limit))
			if not 0 < int(self.special_months or 0) <= calc.SPECIAL_MONTHS_MAX:
				frappe.throw(_("月の限度時間を超えられる回数は 1〜6 回にしてください。"))
		if not 0 < flt(self.warning_ratio) <= 100:
			frappe.throw(_("注意を出す割合は 1〜100 % にしてください。"))
		self.validate_overlap()

	def validate_overlap(self):
		others = frappe.get_all("JP Overtime Agreement", filters={
			"company": self.company, "workplace": self.workplace or ("is", "not set"), "docstatus": 1,
			"name": ("!=", self.name), "valid_from": ("<=", self.valid_to), "valid_to": (">=", self.valid_from),
		}, pluck="name")
		if others:
			frappe.throw(_("同じ事業場で有効期間が重なる 36 協定があります：{0}").format(", ".join(others)))

	def to_calc(self):
		return calc.Agreement(
			monthly_limit=flt(self.monthly_limit), annual_limit=flt(self.annual_limit),
			special_clause=bool(self.special_clause), special_monthly_limit=flt(self.special_monthly_limit),
			special_annual_limit=flt(self.special_annual_limit), special_months=int(self.special_months or 0),
			warning_ratio=flt(self.warning_ratio) / 100,
		)

	@property
	def legal_holiday_index(self):
		return WEEKDAYS.index(self.legal_holiday or "日曜")

	@property
	def week_start_index(self):
		return WEEKDAYS.index(self.week_start or "日曜")


def agreement_for(company, workplace, on_date):
	"""その日に適用される 36 協定。事業場の協定を優先し、なければ会社全体（事業場が空欄）の協定。"""
	on_date = getdate(on_date)
	base = {"company": company, "docstatus": 1, "valid_from": ("<=", on_date), "valid_to": (">=", on_date)}
	for workplace_filter in ([workplace] if workplace else []) + [("is", "not set")]:
		name = frappe.db.get_value("JP Overtime Agreement", {**base, "workplace": workplace_filter}, "name")
		if name:
			return frappe.get_doc("JP Overtime Agreement", name)
	return None
