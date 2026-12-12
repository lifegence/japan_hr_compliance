"""年末調整（JP Year End Adjustment）：給与の集計、扶養親族の読込み、年税額の計算、給与明細での精算。

- 本年の確定した給与明細と、精算する給与明細（本年最後の給与・賞与の下書き）を集計する（前職分は手入力）
- 精算する明細も通常の月分として税額を計算したうえで精算する（「年末調整のしかた」の㋺の方法）
- 年末調整を確定すると、精算する明細に「年末調整による徴収」（控除）か「年末調整による還付」（支給）の行を書き込む
- 精算する明細の課税支給額・源泉所得税が年末調整のときから変わっていたら、明細を確定できない
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

from japan_hr_compliance.jp_hr_core.dependents import get_dependent_incomes, get_dependents
from japan_hr_compliance.jp_withholding import calc, nencho
from japan_hr_compliance.jp_withholding import constants as C

DOCTYPE = "JP Year End Adjustment"
ELDERLY_PARENTS = ("父", "母", "祖父", "祖母")

STATUS_DRAFT = "下書き"
STATUS_PENDING = "精算待ち"
STATUS_SETTLED = "精算済み"
STATUS_CANCELLED = "取消"


def component(kind):
	from japan_hr_compliance.jp_withholding.withholding import component_for

	return component_for(kind)


def income_tax_of(slip) -> float:
	comp = component(C.INCOME_TAX)
	return sum(flt(r.amount) for r in slip.get("deductions") if comp and r.salary_component == comp.name)


# ---------------------------------------------------------------------------
# 集計と扶養親族
# ---------------------------------------------------------------------------


def year_slips(doc):
	names = frappe.get_all("Salary Slip", filters={"employee": doc.employee, "company": doc.company, "docstatus": 1,
		"posting_date": ("between", (f"{doc.year}-01-01", f"{doc.year}-12-31")), "name": ("!=", doc.target_slip or "")},
		pluck="name", order_by="posting_date asc")
	slips = [frappe.get_doc("Salary Slip", n) for n in names]
	if doc.target_slip and not cint(doc.no_adjustment):
		target = frappe.get_doc("Salary Slip", doc.target_slip)
		if target.employee != doc.employee or getdate(target.posting_date).year != cint(doc.year):
			frappe.throw(_("精算する給与明細は、この従業員の {0} 年に支払う明細にしてください。").format(doc.year))
		if target.docstatus != 0:
			frappe.throw(_("精算する給与明細は下書きの明細にしてください（{0}）。").format(target.name))
		slips.append(target)
	return slips


def collect(doc):
	pay_salary = pay_bonus = withheld = si = 0.0
	slips = year_slips(doc)
	for slip in slips:
		bonus = flt(slip.get("jp_taxable_bonus"))
		pay_bonus += bonus
		pay_salary += flt(slip.get("jp_taxable_pay")) - bonus
		withheld += income_tax_of(slip)
		si += flt(slip.get("jp_tax_si_amount"))
		if doc.target_slip and slip.name == doc.target_slip:
			doc.target_taxable = flt(slip.get("jp_taxable_pay"))
			doc.target_tax = income_tax_of(slip)
	doc.slip_count = len(slips)
	doc.pay_salary = pay_salary + flt(doc.prior_pay)
	doc.pay_bonus = pay_bonus
	doc.pay_total = doc.pay_salary + doc.pay_bonus
	doc.withheld_total = withheld + flt(doc.prior_tax)
	doc.si_from_pay = si + flt(doc.prior_si)


def load_family(doc):
	"""従業員の扶養親族と、その年分の所得見積から「配偶者・扶養親族等」を作る。"""
	incomes = {r.dependent_name: r for r in get_dependent_incomes(doc.employee, cint(doc.year))}
	for dep in get_dependents(doc.employee):
		income = incomes.get(dep.dependent_name)
		age = nencho.age_at_year_end(getdate(dep.birth_date), cint(doc.year)) if dep.birth_date else None
		doc.append("family", {
			"dependent_name": dep.dependent_name, "relation": dep.relation, "birth_date": dep.birth_date,
			"income": flt(income.estimated_income) if income else 0, "cohabiting": dep.cohabiting,
			"disability": dep.disability_class if dep.disability_class in ("一般障害者", "特別障害者", "同居特別障害者") else "",
			"non_resident": dep.non_resident,
			"elderly_parent_cohabiting": 1 if (dep.relation in ELDERLY_PARENTS and cint(dep.cohabiting) and age is not None
				and age >= 70) else 0,
		})
	emp = frappe.db.get_value("Employee", doc.employee, ["jp_tax_self_disability", "jp_tax_self_widow",
		"jp_tax_working_student"], as_dict=True)
	doc.self_disability = doc.self_disability or emp.jp_tax_self_disability
	doc.self_widow = doc.self_widow or emp.jp_tax_self_widow
	doc.working_student = doc.working_student or emp.jp_tax_working_student


# ---------------------------------------------------------------------------
# 計算
# ---------------------------------------------------------------------------

RESULT_FIELDS = {
	"salary_income": "salary_income", "income_adjustment": "income_adjustment",
	"salary_income_adjusted": "salary_income_adjusted", "life_insurance": "life_deduction", "earthquake": "earthquake_deduction",
	"spouse": "spouse_deduction", "specified_relative": "specified_relative_deduction", "dependents_total": "dependents_deduction",
	"basic": "basic_deduction", "total_deductions": "total_deductions", "taxable": "taxable", "computed_tax": "computed_tax",
	"housing_loan": "housing_loan", "annual_income_tax": "annual_income_tax", "annual_tax": "annual_tax", "difference": "difference",
}


def compute(doc):
	collect(doc)
	if cint(doc.no_adjustment):
		for field in RESULT_FIELDS.values():
			doc.set(field, 0)
		doc.si_total = doc.si_from_pay
		doc.calculation_note = ""
		return None
	if not doc.target_slip:
		frappe.throw(_("精算する給与明細を選んでください。"))
	family = [nencho.Family(name=f.dependent_name, relation=f.relation or "", birth_date=getdate(f.birth_date) if f.birth_date else None,
		income=flt(f.income), cohabiting=bool(cint(f.cohabiting)), disability=f.disability or "",
		non_resident=bool(cint(f.non_resident)), elderly_parent_cohabiting=bool(cint(f.elderly_parent_cohabiting)))
		for f in doc.family]
	eligible = {"適用する": True, "適用しない": False}.get(doc.adjustment_eligible)
	doc.si_total = flt(doc.si_from_pay) + flt(doc.si_declared) + flt(doc.small_business)
	try:
		r = nencho.compute(cint(doc.year), salary=doc.pay_total, withheld=doc.withheld_total, social_insurance=doc.si_total,
			family=family, self_disability=doc.self_disability or "", self_widow=doc.self_widow or "",
			working_student=bool(cint(doc.working_student)),
			life=dict(new_general=doc.life_new_general, old_general=doc.life_old_general, care_medical=doc.life_care,
				new_pension=doc.life_new_pension, old_pension=doc.life_old_pension),
			earthquake=doc.earthquake, old_long_term=doc.old_long_term, housing_loan=doc.housing_loan_credit,
			adjustment_eligible=eligible)
	except calc.TaxTableNotFound as e:
		frappe.throw(_(str(e)))
	for key, field in RESULT_FIELDS.items():
		doc.set(field, getattr(r, key))
	by_name = {}
	for d in r.details:
		by_name.setdefault(d.name, []).append(d)
	for row in doc.family:
		items = by_name.get(row.dependent_name, [])
		row.deduction_kind = "・".join(i.kind for i in items)
		row.deduction_amount = sum(i.amount for i in items)
	lines = [f"{d.name}：{d.kind} {d.amount:,} 円" for d in r.details]
	if any(cint(f.non_resident) for f in doc.family):
		lines.append("国外居住親族を含む：親族関係書類（・送金関係書類）を確認したうえで控除の対象にしてください")
	doc.calculation_note = "\n".join(lines)
	return r


# ---------------------------------------------------------------------------
# 給与明細での精算
# ---------------------------------------------------------------------------


def adjustment_for_slip(slip):
	if not slip.name or slip.is_new():
		return None
	return frappe.db.get_value(DOCTYPE, {"target_slip": slip.name, "docstatus": 1},
		["name", "difference", "target_taxable", "target_tax"], as_dict=True)


def _replace(slip, parentfield, kind, amount):
	comp = component(kind)
	if not comp:
		return
	slip.set(parentfield, [r for r in slip.get(parentfield) if r.salary_component != comp.name])
	if amount:
		slip.append(parentfield, {"salary_component": comp.name, "abbr": comp.salary_component_abbr, "amount": amount,
			"default_amount": amount, "depends_on_payment_days": 0})


def apply_refund(slip):
	"""超過額（還付）を支給の行に（総支給額の計算の前に呼ぶ）。"""
	adj = adjustment_for_slip(slip)
	_replace(slip, "earnings", C.YEAR_END_REFUND, -flt(adj.difference) if adj and flt(adj.difference) < 0 else 0)


def apply_collection(slip):
	"""不足額（徴収）を控除の行に。"""
	adj = adjustment_for_slip(slip)
	_replace(slip, "deductions", C.YEAR_END_COLLECT, flt(adj.difference) if adj and flt(adj.difference) > 0 else 0)


def validate_slip_submit(slip):
	adj = adjustment_for_slip(slip)
	if not adj:
		return
	if abs(flt(slip.get("jp_taxable_pay")) - flt(adj.target_taxable)) >= 1 or abs(income_tax_of(slip) - flt(adj.target_tax)) >= 1:
		frappe.throw(_("年末調整 {0} の後に、この明細の課税支給額か源泉所得税が変わりました。年末調整を取り消して計算し直してください。")
			.format(adj.name))


def on_slip_submit(slip, cancel=False):
	adj = adjustment_for_slip(slip)
	if adj:
		frappe.db.set_value(DOCTYPE, adj.name, "status", STATUS_PENDING if cancel else STATUS_SETTLED, update_modified=False)


def refresh_target(doc):
	if doc.target_slip and frappe.db.get_value("Salary Slip", doc.target_slip, "docstatus") == 0:
		slip = frappe.get_doc("Salary Slip", doc.target_slip)
		slip.save()


# ---------------------------------------------------------------------------
# 源泉徴収票・法定調書の作成用データ
# ---------------------------------------------------------------------------


def statement(doc) -> frappe._dict:
	"""給与所得の源泉徴収票の記載事項。"""
	if isinstance(doc, str):
		doc = frappe.get_doc(DOCTYPE, doc)
	year = cint(doc.year)
	emp = frappe.db.get_value("Employee", doc.employee, ["employee_name", "date_of_birth", "date_of_joining", "relieving_date"],
		as_dict=True)
	out = frappe._dict(year=year, employee=doc.employee, name=doc.employee_name or emp.employee_name,
		birth_date=emp.date_of_birth, pay_total=flt(doc.pay_total), withheld=flt(doc.annual_tax) if not cint(doc.no_adjustment)
		else flt(doc.withheld_total), adjusted=not cint(doc.no_adjustment),
		salary_income=flt(doc.salary_income_adjusted), total_deductions=flt(doc.total_deductions),
		si_total=flt(doc.si_total), small_business=flt(doc.small_business), life=flt(doc.life_deduction),
		earthquake=flt(doc.earthquake_deduction), housing_loan=flt(doc.housing_loan), housing_loan_available=flt(doc.housing_loan_credit),
		spouse_deduction=flt(doc.spouse_deduction), specified_relative=flt(doc.specified_relative_deduction),
		basic=flt(doc.basic_deduction), income_adjustment=flt(doc.income_adjustment),
		life_new_general=flt(doc.life_new_general), life_old_general=flt(doc.life_old_general), life_care=flt(doc.life_care),
		life_new_pension=flt(doc.life_new_pension), life_old_pension=flt(doc.life_old_pension), old_long_term=flt(doc.old_long_term),
		self_disability=doc.self_disability or "", self_widow=doc.self_widow or "", working_student=cint(doc.working_student),
		prior_pay=flt(doc.prior_pay), prior_si=flt(doc.prior_si), prior_tax=flt(doc.prior_tax), prior_company=doc.prior_company or "",
		joined=emp.date_of_joining if emp.date_of_joining and getdate(emp.date_of_joining).year == year else None,
		left=emp.relieving_date if emp.relieving_date and getdate(emp.relieving_date).year == year else None,
		spouse="", spouse_elderly=False, specified=0, elderly=0, elderly_cohabiting=0, general=0, under16=0,
		special_disabled=0, special_disabled_cohabiting=0, disabled=0, non_resident=0, family=[])
	for row in doc.family:
		kinds = (row.deduction_kind or "").split("・")
		age = nencho.age_at_year_end(getdate(row.birth_date), year) if row.birth_date else None
		if row.relation == nencho.SPOUSE and ("配偶者控除" in kinds or "配偶者特別控除" in kinds):
			out.spouse = "有"
			out.spouse_elderly = "配偶者控除" in kinds and age is not None and age >= 70
		out.specified += "特定扶養親族" in kinds
		out.elderly += "老人扶養親族" in kinds or "同居老親等" in kinds
		out.elderly_cohabiting += "同居老親等" in kinds
		out.general += "一般の控除対象扶養親族" in kinds
		if row.relation != nencho.SPOUSE and age is not None and age < 16 and flt(row.income) <= 620000:
			out.under16 += 1
		out.special_disabled += "特別障害者" in kinds or "同居特別障害者" in kinds
		out.special_disabled_cohabiting += "同居特別障害者" in kinds
		out.disabled += "一般障害者" in kinds
		out.non_resident += cint(row.non_resident) and bool(row.deduction_kind)
		if row.deduction_kind or (age is not None and age < 16):
			out.family.append(frappe._dict(name=row.dependent_name, relation=row.relation, kind=row.deduction_kind or "16歳未満の扶養親族"))
	return out


def jp_withholding_statement(name):
	"""帳票（Jinja）から呼ぶ。"""
	return statement(name)
