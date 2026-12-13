"""給与計算（JP Payroll）の項目と給与項目の準備。"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from japan_hr_compliance.jp_payroll import constants as C
from japan_hr_compliance.jp_social_insurance import constants as SI

SALARY_COMPONENT_FIELDS = [
	dict(fieldname="jp_payroll_section", label="給与計算（日本）", fieldtype="Section Break", insert_after="jp_ei_target",
		collapsible=1),
	dict(fieldname="jp_payroll_kind", label="給与計算の種別", fieldtype="Select", options="\n" + "\n".join(C.KINDS),
		insert_after="jp_payroll_section", description="割増賃金・欠勤控除の行は、勤怠の月次集計から自動で計算して書き込む"),
	dict(fieldname="jp_premium_base", label="割増賃金の基礎に含める", fieldtype="Check", insert_after="jp_payroll_kind",
		description="基本給・職務手当など。家族手当・通勤手当・別居手当・子女教育手当・住宅手当・臨時の賃金・1 か月を超える期間ごとの賃金は含めない（労基法 第37条第5項・労基則 第21条）"),
]

SALARY_SLIP_FIELDS = [
	dict(fieldname="jp_payroll_slip_section", label="割増賃金の計算", fieldtype="Section Break", insert_after="jp_absent_days",
		collapsible=1),
	dict(fieldname="jp_premium_base_amount", label="割増賃金の基礎（月額）", fieldtype="Currency", insert_after="jp_payroll_slip_section",
		read_only=1),
	dict(fieldname="jp_monthly_hours", label="1 か月平均所定労働時間", fieldtype="Float", insert_after="jp_premium_base_amount", read_only=1),
	dict(fieldname="jp_hourly_base", label="1 時間当たりの賃金", fieldtype="Float", insert_after="jp_monthly_hours", read_only=1),
	dict(fieldname="jp_payroll_cb", fieldtype="Column Break", insert_after="jp_hourly_base"),
	dict(fieldname="jp_premium_detail", label="計算の内訳", fieldtype="Small Text", insert_after="jp_payroll_cb", read_only=1),
	dict(fieldname="jp_payroll_manual", label="割増賃金を手動で変更する", fieldtype="Check", insert_after="jp_premium_detail",
		description="オンにすると割増賃金・欠勤控除の行を作り直さない"),
	dict(fieldname="jp_delivery_section", label="交付", fieldtype="Section Break", insert_after="jp_payroll_manual", collapsible=1),
	dict(fieldname="jp_delivery", label="交付の方法", fieldtype="Data", insert_after="jp_delivery_section", read_only=1, no_copy=1,
		allow_on_submit=1),
	dict(fieldname="jp_delivered_on", label="交付日時", fieldtype="Datetime", insert_after="jp_delivery", read_only=1, no_copy=1,
		allow_on_submit=1),
]


def ensure_components():
	for name, abbr, component_type in C.COMPONENTS:
		if frappe.db.exists("Salary Component", {"jp_payroll_kind": name}):
			continue
		if frappe.db.exists("Salary Component", name):
			frappe.db.set_value("Salary Component", name, "jp_payroll_kind", name)
			continue
		values = {"doctype": "Salary Component", "salary_component": name, "salary_component_abbr": abbr, "type": component_type,
			"jp_payroll_kind": name, "depends_on_payment_days": 0}
		if component_type == "Earning":
			# 割増賃金は社保の報酬（非固定的賃金）、雇用保険の対象賃金
			values["jp_fixed_wage"] = SI.NON_FIXED
		frappe.get_doc(values).insert(ignore_permissions=True)


# 賃金テーブル（等級・号俸）（#12）。標準の grade は従業員マスタから入る読み取り専用の欄で、
# 日付ごとの履歴にならないため、割当に専用の等級を持つ（選択肢は HRMS 標準の Employee Grade）
SSA_FIELDS = [
	dict(fieldname="jp_grade", label="等級（賃金テーブル・退職金）", fieldtype="Link", options="Employee Grade", insert_after="grade"),
	dict(fieldname="jp_wage_table", label="賃金テーブル", fieldtype="Link", options="JP Wage Table", insert_after="jp_grade",
		description="等級と号俸を入れると、基本給（base）を賃金テーブルの金額にする"),
	dict(fieldname="jp_wage_step", label="号俸", fieldtype="Int", insert_after="jp_wage_table", depends_on="jp_wage_table"),
]


def after_migrate():
	create_custom_fields({"Salary Component": SALARY_COMPONENT_FIELDS, "Salary Slip": SALARY_SLIP_FIELDS,
		"Salary Structure Assignment": SSA_FIELDS}, update=True)
	ensure_components()
