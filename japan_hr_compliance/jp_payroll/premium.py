"""割増賃金と欠勤控除の行を給与明細に書き込む（労基法 第37条）。

元になる時間は、確定した勤怠の月次集計（JP Attendance Summary）から Salary Slip に写した値（jp_overtime_hours など）。

1 時間当たりの賃金（割増賃金の基礎）
- 月給：「割増賃金の基礎に含める」給与項目の金額 ÷ 1 か月平均所定労働時間
- 日給：給与構造の割当の基本額 ÷ 1 日の所定労働時間
- 時給：給与構造の割当の基本額
各行の金額は 1 円未満を四捨五入する（昭和63年3月14日 基発第150号）。
"""

from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe import _
from frappe.utils import cint, flt

from japan_hr_compliance.jp_hr_core.contract import get_contract_at
from japan_hr_compliance.jp_payroll import constants as C
from japan_hr_compliance.jp_payroll.doctype.jp_payroll_settings.jp_payroll_settings import (
	get_settings,
)


def yen(value):
	return float(Decimal(str(value)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def round_hours(hours, method):
	"""月の合計時間の端数処理。30 分未満は切り捨て、30 分以上は 1 時間に切り上げる。"""
	if method != "30分未満切捨て・30分以上切上げ":
		return flt(hours)
	whole = int(flt(hours))
	return whole + (1 if flt(hours) - whole >= 0.5 else 0)


def monthly_hours(contract, settings):
	"""1 か月平均所定労働時間。"""
	if settings.monthly_hours_basis == "固定値":
		return flt(settings.fixed_monthly_hours)
	if not contract:
		return 0.0
	if cint(contract.annual_days) and flt(contract.daily_hours):
		return cint(contract.annual_days) * flt(contract.daily_hours) / 12
	return flt(contract.weekly_hours) * 52 / 12


def kind_of(component):
	cache = getattr(frappe.local, "jp_payroll_kind_cache", None)
	if cache is None:
		cache = frappe.local.jp_payroll_kind_cache = {}
	if component not in cache:
		cache[component] = frappe.db.get_value("Salary Component", component, ["jp_payroll_kind", "jp_premium_base"], as_dict=True) \
			or frappe._dict()
	return cache[component]


def component_for(kind):
	row = frappe.db.get_value("Salary Component", {"jp_payroll_kind": kind, "disabled": 0}, ["name", "salary_component_abbr"], as_dict=True)
	if not row:
		frappe.throw(_("給与計算の種別「{0}」の給与項目（Salary Component）がありません。").format(kind), title=_("給与計算"))
	return row


def hourly_base(slip, contract, settings):
	"""(1 時間当たりの賃金, 割増賃金の基礎の月額, 1 か月平均所定労働時間)。"""
	wage_type = contract.wage_type if contract else "月給"
	base = sum(flt(r.default_amount or r.amount) for r in slip.earnings if kind_of(r.salary_component).jp_premium_base)
	if wage_type in ("時給", "日給"):
		ssa_base = flt(frappe.db.get_value("Salary Structure Assignment", {"employee": slip.employee, "docstatus": 1,
			"from_date": ("<=", slip.start_date)}, "base", order_by="from_date desc"))
		if wage_type == "時給":
			return ssa_base, base, 0.0
		daily = flt(contract.daily_hours) or 8.0
		return ssa_base / daily, base, 0.0
	hours = monthly_hours(contract, settings)
	return (base / hours if hours else 0.0), base, hours


def lines(slip, contract, settings, hourly):
	"""{種別: (時間, 率, 金額)}。管理監督者は時間外・休日の割増の対象外で、深夜の割増だけを払う（労基法 第41条）。"""
	rnd = settings.hours_rounding
	ot_total = round_hours(slip.get("jp_overtime_hours"), rnd)
	over60 = round_hours(slip.get("jp_over60_hours"), rnd)
	out = {
		C.OVERTIME: (max(0.0, ot_total - over60), 1 + flt(settings.rate_overtime) / 100),
		C.OVER60: (over60, 1 + flt(settings.rate_over60) / 100),
		C.HOLIDAY: (round_hours(slip.get("jp_legal_holiday_hours"), rnd), 1 + flt(settings.rate_holiday) / 100),
		C.NIGHT: (round_hours(slip.get("jp_night_hours"), rnd), flt(settings.rate_night) / 100),
	}
	if cint(settings.pay_within_legal):
		out[C.WITHIN_LEGAL] = (round_hours(slip.get("jp_within_legal_hours"), rnd), 1 + flt(settings.rate_within_legal) / 100)
	if contract and contract.is_manager:
		out = {C.NIGHT: out[C.NIGHT]}
	return {k: (h, rate, yen(hourly * rate * h)) for k, (h, rate) in out.items() if h > 0}


def replace_rows(slip, parentfield, kinds, amounts):
	kept = [r for r in slip.get(parentfield) if kind_of(r.salary_component).jp_payroll_kind not in kinds]
	slip.set(parentfield, kept)
	for kind in kinds:
		amount = flt(amounts.get(kind))
		if not amount:
			continue
		comp = component_for(kind)
		slip.append(parentfield, {"salary_component": comp.name, "abbr": comp.salary_component_abbr, "amount": amount,
			"default_amount": amount, "additional_amount": 0, "depends_on_payment_days": 0, "do_not_include_in_total": 0})


def apply_earnings(slip):
	"""earnings の計算の後（総支給額の前）に呼ぶ。"""
	if not slip.employee or cint(slip.get("jp_payroll_manual")):
		return
	settings = get_settings(slip.company)
	if not settings:
		# 設定のない会社では自動の行を作らない（前に作った行も外す）
		replace_rows(slip, "earnings", C.EARNING_KINDS, {})
		return
	contract = get_contract_at(slip.employee, slip.end_date) or get_contract_at(slip.employee, slip.start_date)
	hourly, base, hours = hourly_base(slip, contract, settings)
	slip.jp_hourly_base = round(hourly, 2)
	slip.jp_premium_base_amount = base
	slip.jp_monthly_hours = round(hours, 2)
	result = lines(slip, contract, settings, hourly)
	replace_rows(slip, "earnings", C.EARNING_KINDS, {k: v[2] for k, v in result.items()})
	slip.jp_premium_detail = "\n".join(
		_("{0}：{1} 時間 × {2} 円 × {3} = {4} 円").format(k, h, round(hourly, 2), rate, int(amount)) for k, (h, rate, amount) in result.items())
	slip._jp_contract = contract
	slip._jp_settings = settings


def apply_deductions(slip):
	"""deductions の計算の後に呼ぶ。欠勤控除（月給の者）。"""
	if not slip.employee or cint(slip.get("jp_payroll_manual")):
		return
	settings = getattr(slip, "_jp_settings", None) or get_settings(slip.company)
	amounts = {}
	if not settings:
		replace_rows(slip, "deductions", C.DEDUCTION_KINDS, amounts)
		return
	contract = getattr(slip, "_jp_contract", None)
	if cint(settings.absence_deduction) and flt(slip.get("jp_absent_days")) and contract and contract.wage_type == "月給" \
			and flt(contract.monthly_days):
		amounts[C.ABSENCE] = yen(flt(slip.jp_premium_base_amount) / flt(contract.monthly_days) * flt(slip.jp_absent_days))
	replace_rows(slip, "deductions", C.DEDUCTION_KINDS, amounts)
	if amounts.get(C.ABSENCE):
		detail = _("欠勤控除：{0} 円 ÷ {1} 日 × {2} 日 = {3} 円").format(int(slip.jp_premium_base_amount), contract.monthly_days,
			slip.jp_absent_days, int(amounts[C.ABSENCE]))
		slip.jp_premium_detail = "\n".join(x for x in (slip.get("jp_premium_detail"), detail) if x)
