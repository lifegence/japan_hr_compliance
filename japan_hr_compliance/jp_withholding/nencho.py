"""年末調整の計算。データベースに依存しない。

国税庁「年末調整のしかた」の手順（給与所得控除後の給与等の金額 → 所得金額調整控除 → 所得控除 →
課税給与所得金額 → 算出所得税額 → 住宅借入金等特別控除 → 年調年税額 → 過不足額）に従う。
表と金額は tax_tables/nencho_r8.json（令和8年分）。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from functools import lru_cache

from japan_hr_compliance.jp_withholding.calc import TABLE_DIR, TaxTableNotFound

FILES = ("nencho_r8.json",)

SPOUSE = "配偶者"


def D(v) -> Decimal:
	return v if isinstance(v, Decimal) else Decimal(str(v or 0))


def floor(v, unit=1) -> int:
	return int((D(v) / unit).quantize(Decimal("1"), rounding=ROUND_DOWN)) * unit


def ceil(v) -> int:
	return int(D(v).quantize(Decimal("1"), rounding=ROUND_UP))


@lru_cache(maxsize=None)
def _tables():
	out = []
	for name in FILES:
		with open(os.path.join(TABLE_DIR, name), encoding="utf-8") as f:
			out.append(json.load(f))
	return out


def table_for(year: int) -> dict:
	for t in _tables():
		if t["year_from"] <= year and (t["year_to"] is None or year <= t["year_to"]):
			return t
	raise TaxTableNotFound(f"{year} 年分の年末調整の表がありません")


def age_at_year_end(birth_date: date, year: int) -> int:
	end = date(year, 12, 31)
	return end.year - birth_date.year - ((end.month, end.day) < (birth_date.month, birth_date.day))


# ---------------------------------------------------------------------------
# 給与所得控除後の給与等の金額・所得金額調整控除
# ---------------------------------------------------------------------------


def salary_income(year: int, salary) -> int:
	"""年末調整等のための給与所得控除後の給与等の金額。"""
	s = table_for(year)["salary"]
	a = floor(salary)
	if a < s["zero_under"]:
		return 0
	if a < s["minus_until"]:
		return a - s["minus"]
	for lo, hi, value in s["rows"]:
		if lo <= a < hi:
			return value
	for lo, hi, rate, minus in s["formulas"]:
		if lo <= a < hi:
			return floor(D(a) * D(rate) - minus)
	raise TaxTableNotFound(f"給与の総額 {a:,} 円は年末調整の対象になりません（{s['limit']:,} 円超）")


def income_adjustment(year: int, salary) -> int:
	"""所得金額調整控除額（子ども・特別障害者等を有する者等。最高 15 万円、1 円未満切上げ）。"""
	p = table_for(year)["income_adjustment"]
	a = min(floor(salary), p["cap_income"])
	if a <= p["threshold"]:
		return 0
	return ceil(D(a - p["threshold"]) * D(p["rate"]))


# ---------------------------------------------------------------------------
# 所得控除
# ---------------------------------------------------------------------------


def _formula(rows, amount) -> int:
	amount = floor(amount)
	if amount <= 0:
		return 0
	for upper, rate, add in rows:
		if upper is None or amount <= upper:
			return ceil(D(amount) * D(rate) + D(add)) if rate else int(add)
	return 0


def life_insurance(year: int, new_general=0, old_general=0, care_medical=0, new_pension=0, old_pension=0,
		has_under23=False) -> int:
	"""生命保険料の控除額（一般・介護医療・個人年金の合計、最高 12 万円）。"""
	p = table_for(year)["life"]
	new_rows = p["new_under23"] if has_under23 else p["new"]
	cap = p["combined_cap_under23"] if has_under23 else p["combined_cap"]

	def part(new, old, rows_new, cap_):
		a, b = _formula(rows_new, new), _formula(p["old"], old)
		if new and old:
			return max(a, b, min(a + b, cap_))
		return a if new else b

	general = part(new_general, old_general, new_rows, cap)
	pension = part(new_pension, old_pension, p["new"], p["combined_cap"])
	care = _formula(p["new"], care_medical)
	return min(general + care + pension, p["total_cap"])


def earthquake_insurance(year: int, earthquake=0, old_long_term=0) -> int:
	p = table_for(year)["earthquake"]
	return min(min(floor(earthquake), p["cap"]) + _formula(p["old_long"], old_long_term), p["cap"])


def basic_deduction(year: int, total_income) -> int:
	for upper, amount in table_for(year)["basic"]:
		if total_income <= upper:
			return amount
	return 0


def spouse_deduction(year: int, own_income, spouse_income, spouse_age) -> tuple[int, str]:
	"""(配偶者控除額又は配偶者特別控除額, 区分)。own_income・spouse_income は合計所得金額。"""
	p = table_for(year)["spouse"]
	col = next((i for i, upper in enumerate(p["income_columns"]) if own_income <= upper), None)
	if col is None:
		return 0, ""
	if spouse_income <= p["deduction_limit"]:
		elderly = spouse_age is not None and spouse_age >= table_for(year)["ages"]["elderly_min"]
		return (p["deduction_elderly"] if elderly else p["deduction"])[col], "配偶者控除"
	for upper, amounts in p["special"]:
		if spouse_income <= upper:
			return amounts[col], "配偶者特別控除"
	return 0, ""


def specified_relative_deduction(year: int, income) -> int:
	t = table_for(year)
	if income <= t["dependent_income_limit"]:
		return 0
	for upper, amount in t["specified_relative"]:
		if income <= upper:
			return amount
	return 0


@dataclass
class Family:
	name: str
	relation: str
	birth_date: date | None
	income: float = 0  # 合計所得金額の見積額
	cohabiting: bool = False
	disability: str = ""  # 一般障害者・特別障害者・同居特別障害者
	non_resident: bool = False
	elderly_parent_cohabiting: bool = False  # 同居老親等


@dataclass
class Deduction:
	name: str
	kind: str
	amount: int


@dataclass
class Result:
	salary: int = 0
	salary_income: int = 0
	income_adjustment: int = 0
	salary_income_adjusted: int = 0
	social_insurance: int = 0
	life_insurance: int = 0
	earthquake: int = 0
	spouse: int = 0
	specified_relative: int = 0
	dependents_total: int = 0
	basic: int = 0
	total_deductions: int = 0
	taxable: int = 0
	computed_tax: int = 0
	housing_loan: int = 0
	annual_income_tax: int = 0
	annual_tax: int = 0
	withheld: int = 0
	difference: int = 0  # 正：不足額（徴収）、負：超過額（還付）
	details: list = field(default_factory=list)


def family_deductions(year: int, family: list[Family], self_disability="", self_widow="", working_student=False,
		own_income=0) -> tuple[list[Deduction], int, int]:
	"""(扶養控除・障害者等の控除の内訳, 配偶者（特別）控除額, 特定親族特別控除額)。"""
	t = table_for(year)
	ages, deps = t["ages"], t["dependents"]
	out, spouse_amount, specified_total = [], 0, 0
	for f in family:
		age = age_at_year_end(f.birth_date, year) if f.birth_date else None
		if f.relation == SPOUSE:
			amount, kind = spouse_deduction(year, own_income, f.income, age)
			if amount:
				out.append(Deduction(f.name, kind, amount))
				spouse_amount = amount
			# 同一生計配偶者（合計所得金額 62 万円以下）の障害者控除
			in_family = f.income <= t["dependent_income_limit"]
		else:
			in_family = f.income <= t["dependent_income_limit"]
			if in_family and age is not None and age >= ages["dependent_min"]:
				if ages["specified_min"] <= age <= ages["specified_max"]:
					out.append(Deduction(f.name, "特定扶養親族", deps["specified"]))
				elif age >= ages["elderly_min"]:
					kind, amount = (("同居老親等", deps["elderly_cohabiting"]) if f.elderly_parent_cohabiting
						else ("老人扶養親族", deps["elderly"]))
					out.append(Deduction(f.name, kind, amount))
				else:
					out.append(Deduction(f.name, "一般の控除対象扶養親族", deps["general"]))
			elif age is not None and ages["specified_min"] <= age <= ages["specified_max"]:
				amount = specified_relative_deduction(year, f.income)
				if amount:
					out.append(Deduction(f.name, "特定親族特別控除", amount))
					specified_total += amount
		if in_family and f.disability in t["disability"]:
			out.append(Deduction(f.name, f.disability, t["disability"][f.disability]))
	if self_disability in t["disability"]:
		out.append(Deduction("本人", self_disability, t["disability"][self_disability]))
	if self_widow == "寡婦":
		out.append(Deduction("本人", "寡婦", t["widow"]))
	elif self_widow == "ひとり親":
		out.append(Deduction("本人", "ひとり親", t["single_parent"]))
	if working_student:
		out.append(Deduction("本人", "勤労学生", t["working_student"]))
	return out, spouse_amount, specified_total


def has_dependent_under23(year: int, family: list[Family]) -> bool:
	"""年齢 23 歳未満の扶養親族を有するか（生命保険料控除の特例・所得金額調整控除）。"""
	t = table_for(year)
	for f in family:
		if f.relation == SPOUSE or not f.birth_date:
			continue
		if f.income <= t["dependent_income_limit"] and age_at_year_end(f.birth_date, year) < 23:
			return True
	return False


def has_special_disability(family: list[Family], self_disability="") -> bool:
	return self_disability == "特別障害者" or any(f.disability in ("特別障害者", "同居特別障害者") for f in family)


def compute(year: int, *, salary, withheld, social_insurance, family: list[Family] | None = None, self_disability="",
		self_widow="", working_student=False, life: dict | None = None, earthquake=0, old_long_term=0,
		housing_loan=0, adjustment_eligible=None) -> Result:
	"""年調年税額と過不足額。

	social_insurance は給与からの控除分と申告分（小規模企業共済等掛金を含む）の合計。
	adjustment_eligible が None なら、23 歳未満の扶養親族・特別障害者の有無から所得金額調整控除の対象かを判定する。
	"""
	t = table_for(year)
	family = family or []
	r = Result(salary=floor(salary), withheld=floor(withheld))
	r.salary_income = salary_income(year, r.salary)
	if adjustment_eligible is None:
		adjustment_eligible = has_dependent_under23(year, family) or has_special_disability(family, self_disability)
	r.income_adjustment = income_adjustment(year, r.salary) if adjustment_eligible else 0
	r.salary_income_adjusted = max(r.salary_income - r.income_adjustment, 0)
	own_income = r.salary_income_adjusted  # 給与所得だけの場合の合計所得金額
	r.social_insurance = floor(social_insurance)
	r.life_insurance = life_insurance(year, **(life or {}), has_under23=has_dependent_under23(year, family))
	r.earthquake = earthquake_insurance(year, earthquake, old_long_term)
	items, r.spouse, r.specified_relative = family_deductions(year, family, self_disability, self_widow, working_student,
		own_income)
	r.details = items
	r.dependents_total = sum(i.amount for i in items) - r.spouse - r.specified_relative
	r.basic = basic_deduction(year, own_income)
	r.total_deductions = (r.social_insurance + r.life_insurance + r.earthquake + r.spouse + r.specified_relative
		+ r.dependents_total + r.basic)
	r.taxable = floor(max(r.salary_income_adjusted - r.total_deductions, 0), 1000)
	if r.taxable > t["taxable_limit"]:
		raise TaxTableNotFound(f"課税給与所得金額 {r.taxable:,} 円は年末調整の対象になりません")
	for upper, rate, minus in t["rates"]:
		if r.taxable <= upper:
			r.computed_tax = floor(D(r.taxable) * D(rate) - minus)
			break
	r.housing_loan = min(floor(housing_loan), r.computed_tax)
	r.annual_income_tax = r.computed_tax - r.housing_loan
	r.annual_tax = floor(D(r.annual_income_tax) * D(t["reconstruction"]), 100)
	r.difference = r.annual_tax - r.withheld
	return r
