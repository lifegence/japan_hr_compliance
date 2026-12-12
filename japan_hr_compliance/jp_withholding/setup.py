"""源泉所得税・住民税（JP Withholding）の項目と給与項目の準備。"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from japan_hr_compliance.jp_withholding import constants as C


def _opts(values, blank=True):
	return ("\n" if blank else "") + "\n".join(v for v in values if v)


SALARY_COMPONENT_FIELDS = [
	dict(fieldname="jp_withholding_section", label="所得税・住民税", fieldtype="Section Break", insert_after="jp_premium_base",
		collapsible=1),
	dict(fieldname="jp_tax_class", label="所得税の区分", fieldtype="Select", options=_opts(C.TAX_CLASSES, blank=False),
		default=C.TAXABLE, insert_after="jp_withholding_section",
		description="通勤手当は、従業員ごとの非課税限度額を超える部分だけを課税する"),
	dict(fieldname="jp_tax_si_deduction", label="社会保険料等として控除", fieldtype="Check", insert_after="jp_tax_class",
		description="控除のうち、所得税の計算で給与から差し引く社会保険料等（小規模企業共済等掛金など）。健康保険料・厚生年金保険料・雇用保険料は自動で差し引く"),
	dict(fieldname="jp_withholding_kind", label="控除の種別（税）", fieldtype="Select", options=_opts(C.ALL_KINDS),
		insert_after="jp_tax_si_deduction", description="源泉所得税・住民税・年末調整の過不足額の行は自動で計算して書き込む"),
]

EMPLOYEE_FIELDS = [
	dict(fieldname="jp_tax_section", label="源泉徴収・住民税", fieldtype="Section Break", insert_after="jp_residence_card_no",
		collapsible=1, permlevel=2),
	dict(fieldname="jp_tax_column", label="税額表の区分", fieldtype="Select", options=_opts(C.COLUMNS, blank=False), default="甲",
		insert_after="jp_tax_section", permlevel=2,
		description="甲：扶養控除等申告書の提出がある人。乙：提出がない人（従たる給与の扶養控除等申告書の提出がある人を含む）"),
	dict(fieldname="jp_tax_self_disability", label="本人の障害者の区分", fieldtype="Select", options=_opts(C.SELF_DISABILITY),
		insert_after="jp_tax_column", permlevel=2),
	dict(fieldname="jp_tax_self_widow", label="寡婦・ひとり親", fieldtype="Select", options=_opts(C.SELF_WIDOW),
		insert_after="jp_tax_self_disability", permlevel=2),
	dict(fieldname="jp_tax_working_student", label="勤労学生", fieldtype="Check", insert_after="jp_tax_self_widow", permlevel=2),
	dict(fieldname="jp_tax_dependents_manual", label="扶養親族等の数を手入力する", fieldtype="Check", insert_after="jp_tax_working_student",
		permlevel=2, description="オフなら、年分ごとの所得見積と税の区分・扶養親族の障害の区分・本人の区分から数える"),
	dict(fieldname="jp_tax_dependents", label="扶養親族等の数", fieldtype="Int", insert_after="jp_tax_dependents_manual", permlevel=2,
		depends_on="eval:doc.jp_tax_dependents_manual || doc.jp_tax_column=='乙'",
		description="乙欄の人は、従たる給与についての扶養控除等申告書の扶養親族等の数"),
	dict(fieldname="jp_tax_cb1", fieldtype="Column Break", insert_after="jp_tax_dependents"),
	dict(fieldname="jp_commute_means", label="通勤の方法", fieldtype="Select", options=_opts(C.COMMUTE_MEANS),
		insert_after="jp_tax_cb1", permlevel=2),
	dict(fieldname="jp_commute_distance", label="片道の通勤距離（km）", fieldtype="Float", insert_after="jp_commute_means",
		permlevel=2, depends_on="eval:(doc.jp_commute_means||'').includes('自動車')", description="自動車・自転車などを使う部分の通勤経路に沿った長さ"),
	dict(fieldname="jp_commute_fare", label="1 か月の合理的な運賃等", fieldtype="Currency", insert_after="jp_commute_distance",
		permlevel=2, depends_on="eval:(doc.jp_commute_means||'').includes('交通機関')",
		description="最も経済的かつ合理的な経路・方法による運賃・有料道路の料金（定期券は 1 か月当たり）"),
	dict(fieldname="jp_commute_parking", label="1 か月の駐車場等の料金", fieldtype="Currency", insert_after="jp_commute_fare",
		permlevel=2, depends_on="eval:(doc.jp_commute_means||'').includes('自動車')",
		description="勤務先や駅の周辺の駐車場等（令和8年4月以後の支払から、5,000 円まで非課税限度額に加算）"),
]

SALARY_SLIP_FIELDS = [
	dict(fieldname="jp_tax_slip_section", label="所得税・住民税の計算", fieldtype="Section Break", insert_after="jp_payroll_manual",
		collapsible=1),
	dict(fieldname="jp_taxable_pay", label="課税支給額", fieldtype="Currency", insert_after="jp_tax_slip_section", read_only=1),
	dict(fieldname="jp_tax_si_amount", label="社会保険料等", fieldtype="Currency", insert_after="jp_taxable_bonus", read_only=1),
	dict(fieldname="jp_tax_base", label="社会保険料等控除後の金額", fieldtype="Currency", insert_after="jp_tax_si_amount",
		read_only=1, description="通常の給与（賞与を除く）の社会保険料等控除後の金額"),
	dict(fieldname="jp_taxable_bonus", label="課税支給額のうち賞与", fieldtype="Currency", insert_after="jp_taxable_pay",
		read_only=1),
	dict(fieldname="jp_bonus_tax_base", label="社会保険料等控除後の賞与", fieldtype="Currency", insert_after="jp_tax_base",
		read_only=1),
	dict(fieldname="jp_commute_nontaxable", label="非課税の通勤手当", fieldtype="Currency", insert_after="jp_bonus_tax_base", read_only=1),
	dict(fieldname="jp_tax_cb", fieldtype="Column Break", insert_after="jp_commute_nontaxable"),
	dict(fieldname="jp_tax_column", label="税額表の区分", fieldtype="Data", insert_after="jp_tax_cb", read_only=1),
	dict(fieldname="jp_tax_dependents", label="扶養親族等の数", fieldtype="Int", insert_after="jp_tax_column", read_only=1),
	dict(fieldname="jp_tax_detail", label="税額の計算", fieldtype="Small Text", insert_after="jp_tax_dependents", read_only=1),
	dict(fieldname="jp_resident_tax_months", label="住民税の徴収月", fieldtype="Data", insert_after="jp_tax_detail", read_only=1,
		no_copy=1, allow_on_submit=1),
	dict(fieldname="jp_tax_manual", label="所得税・住民税を手動で変更する", fieldtype="Check", insert_after="jp_resident_tax_months",
		description="オンにすると源泉所得税・住民税の行を作り直さない"),
]


def ensure_components():
	for kind, abbr, component_type in C.COMPONENTS:
		if frappe.db.exists("Salary Component", {"jp_withholding_kind": kind}):
			continue
		if frappe.db.exists("Salary Component", kind):
			frappe.db.set_value("Salary Component", kind, "jp_withholding_kind", kind)
			continue
		# 税・精算の行は社会保険・雇用保険の対象外、所得税も非課税
		frappe.get_doc({"doctype": "Salary Component", "salary_component": kind, "salary_component_abbr": abbr,
			"type": component_type, "jp_withholding_kind": kind, "depends_on_payment_days": 0, "jp_si_pay_class": "対象外",
			"jp_ei_target": "対象外", "jp_tax_class": C.NONTAXABLE}).insert(ignore_permissions=True)


def after_migrate():
	create_custom_fields({"Salary Component": SALARY_COMPONENT_FIELDS, "Employee": EMPLOYEE_FIELDS,
		"Salary Slip": SALARY_SLIP_FIELDS}, update=True)
	ensure_components()
