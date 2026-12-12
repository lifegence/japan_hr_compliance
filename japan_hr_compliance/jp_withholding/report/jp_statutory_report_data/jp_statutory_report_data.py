"""法定調書（給与所得の源泉徴収票）・給与支払報告書の作成用データ。

確定した年末調整（「年末調整をしない」で集計だけしたものを含む）を一覧にし、税務署に源泉徴収票を
提出するかを判定する。提出の範囲は「給与所得の源泉徴収票等の法定調書の作成と提出の手引」による。
給与支払報告書は、支払金額にかかわらず全員分を市区町村に提出する。
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from japan_hr_compliance.jp_withholding.year_end import DOCTYPE, statement

# 税務署に提出する支払金額の基準（超える場合に提出）
ADJUSTED_OFFICER = 1500000
ADJUSTED_OTHER = 5000000
NOT_ADJUSTED_LEFT_OFFICER = 500000
NOT_ADJUSTED_LEFT_OTHER = 2500000
NOT_ADJUSTED_HIGH = 20000000
OTSU = 500000


def tax_office_required(s, is_officer, otsu) -> tuple[bool, str]:
	pay = flt(s.pay_total)
	if otsu:
		return pay > OTSU, "扶養控除等申告書の提出なし：50 万円超"
	if s.adjusted:
		limit = ADJUSTED_OFFICER if is_officer else ADJUSTED_OTHER
		return pay > limit, f"年末調整済み（{'役員' if is_officer else '役員以外'}）：{limit // 10000:,} 万円超"
	if pay > NOT_ADJUSTED_HIGH:
		return True, "給与の総額が 2,000 万円超"
	if s.left:
		limit = NOT_ADJUSTED_LEFT_OFFICER if is_officer else NOT_ADJUSTED_LEFT_OTHER
		return pay > limit, f"中途退職（{'役員' if is_officer else '役員以外'}）：{limit // 10000:,} 万円超"
	return False, "年末調整未済：上の区分に当てはまるか確認してください"


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not filters.get("year"):
		frappe.throw(_("年分を選んでください。"))
	conds = {"year": cint(filters.year), "docstatus": 1}
	if filters.get("company"):
		conds["company"] = filters.company
	rows = []
	for name in frappe.get_all(DOCTYPE, filters=conds, pluck="name", order_by="employee asc"):
		doc = frappe.get_doc(DOCTYPE, name)
		s = statement(doc)
		otsu = frappe.db.get_value("Employee", doc.employee, "jp_tax_column") == "乙"
		required, basis = tax_office_required(s, cint(doc.is_officer), otsu)
		rows.append({
			"adjustment": name, "employee": doc.employee, "employee_name": s.name, "adjusted": "済" if s.adjusted else "未済",
			"pay_total": s.pay_total, "salary_income": s.salary_income if s.adjusted else None,
			"total_deductions": s.total_deductions if s.adjusted else None, "withheld": s.withheld, "si_total": s.si_total,
			"life": s.life, "earthquake": s.earthquake, "housing_loan": s.housing_loan, "spouse": s.spouse,
			"spouse_deduction": s.spouse_deduction, "specified": s.specified, "elderly": s.elderly, "general": s.general,
			"under16": s.under16, "disabled": s.disabled + s.special_disabled, "basic": s.basic if s.adjusted else None,
			"income_adjustment": s.income_adjustment, "joined": s.joined, "left": s.left,
			"tax_office": "要" if required else "不要", "basis": basis,
		})
	return columns(), rows


def columns():
	def c(fieldname, label, fieldtype="Currency", width=120, **kw):
		return {"fieldname": fieldname, "label": label, "fieldtype": fieldtype, "width": width, **kw}

	return [
		c("adjustment", "年末調整", "Link", 170, options=DOCTYPE), c("employee", "従業員", "Link", 110, options="Employee"),
		c("employee_name", "氏名", "Data", 120), c("adjusted", "年末調整", "Data", 70),
		c("pay_total", "支払金額"), c("salary_income", "給与所得控除後の金額"), c("total_deductions", "所得控除の額の合計額"),
		c("withheld", "源泉徴収税額"), c("si_total", "社会保険料等の金額"), c("life", "生命保険料の控除額"),
		c("earthquake", "地震保険料の控除額"), c("housing_loan", "住宅借入金等特別控除の額"),
		c("spouse", "控除対象配偶者", "Data", 70), c("spouse_deduction", "配偶者（特別）控除の額"),
		c("specified", "特定扶養親族", "Int", 70), c("elderly", "老人扶養親族", "Int", 70), c("general", "その他の扶養親族", "Int", 70),
		c("under16", "16歳未満", "Int", 70), c("disabled", "障害者", "Int", 70), c("basic", "基礎控除の額"),
		c("income_adjustment", "所得金額調整控除額"), c("joined", "就職日", "Date", 100), c("left", "退職日", "Date", 100),
		c("tax_office", "税務署への提出", "Data", 90), c("basis", "提出の判定", "Data", 260),
	]
