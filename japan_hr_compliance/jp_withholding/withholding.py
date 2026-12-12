"""給与明細の源泉所得税・住民税の行（JP Withholding）。

- 社会保険料の控除行（JP Social Insurance）を書き込んだ後に、hrms の apply_regional_deductions から呼ぶ
- 課税支給額：所得税の区分が「課税」の支給と、通勤手当のうち非課税限度額を超える部分
- 社会保険料等：社保控除の種別がある控除行と「社会保険料等として控除」の控除行
- 賞与明細（賞与の給与項目がある明細）は「賞与に対する源泉徴収税額の算出率の表」、それ以外は月額表
- 給与計算の設定（JP Payroll Settings）で源泉徴収をオンにした会社だけ。「所得税・住民税を手動で変更する」明細は作り直さない
"""

from __future__ import annotations

from datetime import date

import frappe
from frappe import _
from frappe.utils import add_months, cint, flt, get_first_day, get_last_day, getdate

from japan_hr_compliance.jp_hr_core.dependents import get_dependent_incomes, get_dependents
from japan_hr_compliance.jp_payroll.doctype.jp_payroll_settings.jp_payroll_settings import get_settings
from japan_hr_compliance.jp_social_insurance import constants as SI
from japan_hr_compliance.jp_social_insurance.premium import component_meta, is_bonus_component
from japan_hr_compliance.jp_withholding import calc
from japan_hr_compliance.jp_withholding import constants as C
from japan_hr_compliance.jp_withholding import resident_tax

EMPLOYEE_FIELDS = ("jp_tax_column", "jp_tax_self_disability", "jp_tax_self_widow", "jp_tax_working_student",
	"jp_tax_dependents_manual", "jp_tax_dependents", "jp_commute_means", "jp_commute_distance", "jp_commute_fare",
	"jp_commute_parking", "jp_resident_tax_on_leave", "relieving_date")


def component_for(kind):
	cache = getattr(frappe.local, "jp_withholding_component_cache", None)
	if cache is None:
		cache = frappe.local.jp_withholding_component_cache = {}
	if kind not in cache:
		cache[kind] = frappe.db.get_value("Salary Component", {"jp_withholding_kind": kind, "disabled": 0},
			["name", "salary_component_abbr"], as_dict=True)
	return cache[kind]


def replace_rows(slip, amounts: dict):
	"""源泉所得税・住民税の行を作り直す（金額 0 の行は作らない）。"""
	names = {k: component_for(k) for k in C.KINDS}
	ours = {c.name for c in names.values() if c}
	slip.set("deductions", [r for r in slip.get("deductions") if r.salary_component not in ours])
	for kind in C.KINDS:
		comp, amount = names[kind], amounts.get(kind, 0)
		if comp and amount:
			slip.append("deductions", {"salary_component": comp.name, "abbr": comp.salary_component_abbr, "amount": amount,
				"default_amount": amount, "depends_on_payment_days": 0})


# ---------------------------------------------------------------------------
# 扶養親族等の数
# ---------------------------------------------------------------------------


def count_dependents(employee, year, emp=None) -> int:
	"""扶養控除等申告書の扶養親族等の数（源泉控除対象配偶者＋源泉控除対象親族＋障害者等の加算）。"""
	emp = emp or frappe.db.get_value("Employee", employee, EMPLOYEE_FIELDS, as_dict=True)
	if cint(emp.jp_tax_dependents_manual) or emp.jp_tax_column == calc.OTSU:
		return cint(emp.jp_tax_dependents)
	count = 0
	in_family = set()  # 同一生計配偶者・扶養親族（16 歳未満を含む）
	for row in get_dependent_incomes(employee, year):
		if row.tax_class in C.DEPENDENT_TAX_CLASSES:
			count += 1
		elif row.tax_class == C.SPECIFIED_RELATIVE and flt(row.estimated_income) <= C.SPECIFIED_RELATIVE_INCOME_LIMIT:
			count += 1
		if row.tax_class and row.tax_class != "対象外":
			in_family.add(row.dependent_name)
	for dep in get_dependents(employee):
		if dep.dependent_name in in_family and dep.disability_class in C.DISABLED_CLASSES:
			count += 1
	count += bool(emp.jp_tax_self_disability) + bool(emp.jp_tax_self_widow) + bool(cint(emp.jp_tax_working_student))
	return count


# ---------------------------------------------------------------------------
# 明細の計算
# ---------------------------------------------------------------------------


def split_earnings(slip, emp, pay_date):
	"""(通常の課税支給額, 賞与の課税支給額, 非課税の通勤手当)。"""
	names = [r.salary_component for r in slip.get("earnings")]
	meta = component_meta(names)
	tax_class = dict(frappe.get_all("Salary Component", filters={"name": ("in", names or [""])},
		fields=["name", "jp_tax_class"], as_list=True))
	regular = bonus = commute = 0.0
	for row in slip.get("earnings"):
		amount = flt(row.amount)
		cls = tax_class.get(row.salary_component) or C.TAXABLE
		if cls == C.NONTAXABLE:
			continue
		if cls == C.COMMUTE:
			commute += amount
			continue
		if is_bonus_component(meta.get(row.salary_component)):
			bonus += amount
		else:
			regular += amount
	limit = calc.commute_nontaxable_limit(str(pay_date), emp.jp_commute_means or "", emp.jp_commute_distance,
		emp.jp_commute_fare, emp.jp_commute_parking)
	nontaxable = min(commute, limit)
	regular += commute - nontaxable
	return regular, bonus, nontaxable


def social_insurance(slip, regular=0.0, bonus=0.0) -> tuple[float, float]:
	"""社会保険料等の (通常の給与の分, 賞与の分)。

	健康保険・厚生年金は保険料の明細行（jp_si_lines）の区分（月額・賞与）で分け、雇用保険と
	「社会保険料等として控除」の控除は課税支給額の比で分ける。
	"""
	names = [r.salary_component for r in slip.get("deductions")]
	rows = frappe.get_all("Salary Component", filters={"name": ("in", names or [""])},
		fields=["name", "jp_si_component_kind", "jp_tax_si_deduction"])
	si = {r.name for r in rows if r.jp_si_component_kind in SI.DEDUCTION_KINDS or cint(r.jp_tax_si_deduction)}
	total = sum(flt(r.amount) for r in slip.get("deductions") if r.salary_component in si)
	if bonus <= 0:
		return total, 0.0
	if regular <= 0:
		return 0.0, total
	lines = slip.get("jp_si_lines") or []
	bonus_si = sum(flt(l.employee_amount) for l in lines if l.category == SI.LINE_BONUS)
	monthly_si = sum(flt(l.employee_amount) for l in lines if l.category == SI.LINE_MONTHLY)
	rest = max(total - bonus_si - monthly_si, 0)
	bonus_si += round(rest * bonus / (regular + bonus))
	return total - bonus_si, bonus_si


def previous_month_base(slip, pay_date) -> float:
	"""前月中に支払った通常の給与（賞与を除く）の社会保険料等控除後の金額。"""
	prev = add_months(pay_date, -1)
	rows = frappe.get_all("Salary Slip", filters={"employee": slip.employee, "docstatus": 1, "name": ("!=", slip.name or ""),
		"posting_date": ("between", (get_first_day(prev), get_last_day(prev)))},
		fields=["jp_tax_base"])
	return sum(flt(r.jp_tax_base) for r in rows)


def apply(slip):
	if not slip.employee or not slip.posting_date or cint(slip.get("jp_tax_manual")):
		return
	settings = get_settings(slip.company)
	if not settings or not cint(settings.get("withholding")):
		replace_rows(slip, {})
		return
	pay_date = getdate(slip.posting_date)
	emp = frappe.db.get_value("Employee", slip.employee, EMPLOYEE_FIELDS, as_dict=True)
	column = emp.jp_tax_column or calc.KOU
	method = settings.get("withholding_method") or calc.METHOD_TABLE
	try:
		regular, bonus, nontaxable = split_earnings(slip, emp, pay_date)
		regular_si, bonus_si = social_insurance(slip, regular, bonus)
		dependents = count_dependents(slip.employee, pay_date.year, emp)
		tax, lines = 0, []
		base = 0.0
		if regular > 0 or bonus <= 0:
			base = max(regular - regular_si, 0)
			tax += calc.monthly_tax(pay_date.year, base, dependents, column, method)
			label = method if column == calc.KOU else "税額表"
			lines.append(f"月額表 {column}欄（{label}）：社会保険料等控除後の給与 {base:,.0f} 円")
		if bonus > 0:
			bonus_base = max(bonus - bonus_si, 0)
			prev = previous_month_base(slip, pay_date)
			result = calc.bonus_tax(pay_date.year, bonus_base, prev, dependents, column, method)
			tax += result.tax
			lines.append(f"賞与（{result.method}）：社会保険料等控除後の賞与 {bonus_base:,.0f} 円、"
				f"前月の社会保険料等控除後の給与 {prev:,.0f} 円" + (f"、率 {result.rate}%" if result.rate is not None else "")
				+ f" → {result.tax:,} 円")
			slip.jp_bonus_tax_base = bonus_base
		else:
			slip.jp_bonus_tax_base = 0
	except calc.TaxTableNotFound as e:
		frappe.throw(_(str(e)))
	slip.jp_taxable_pay = regular + bonus
	slip.jp_taxable_bonus = bonus
	slip.jp_tax_si_amount = regular_si + bonus_si
	slip.jp_tax_base = base
	slip.jp_commute_nontaxable = nontaxable
	slip.jp_tax_column = column
	slip.jp_tax_dependents = dependents
	amounts = {C.INCOME_TAX: tax}
	lines.append(f"扶養親族等 {dependents} 人 → 源泉所得税 {tax:,} 円")
	if not slip.get("jp_is_bonus"):
		res = resident_tax.amount_for(slip, emp, pay_date)
		amounts[C.RESIDENT_TAX] = res.amount
		if res.note:
			lines.append(res.note)
	slip.jp_tax_detail = "\n".join(lines)
	replace_rows(slip, amounts)
