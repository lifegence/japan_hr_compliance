"""証明書・通知書（在籍証明書・退職証明書・雇用契約期間満了通知書・異動通知書・辞令）。

- 退職証明書は労基法22条1項の事項（使用期間・業務の種類・その事業における地位・賃金・退職の事由（解雇の場合は
  その理由を含む））のうち、本人が請求した事項だけを記載する（同条3項：請求しない事項は記入しない）。
  退職から2年（同法115条の時効）までは、退職した本人も従業員ポータルから請求できる。
- 雇用契約期間満了通知書（雇止めの通知）は「有期労働契約の締結、更新及び雇止めに関する基準」に従い、
  3回以上更新した契約、または1年を超えて継続して雇用している場合は、満了日の30日前までに予告する。
  遅れて作るときは警告を残す（交付は止めない）。雇止めの理由は本人が求めたときに記載する。
- 異動通知書・辞令は発令（JP Personnel Order）から作り、発令の内容を文面にする。
- 書面以外で交付するときは、本人の希望の記録（同意の種類「証明書・通知書の電子交付」）を必須にする。
"""

import frappe
from frappe import _
from frappe.utils import add_years, cint, date_diff, formatdate, getdate, today

ENROLLMENT = "在籍証明書"
RETIREMENT = "退職証明書"
NON_RENEWAL = "雇用契約期間満了通知書"
TRANSFER = "異動通知書"
APPOINTMENT = "辞令"
TYPES = (ENROLLMENT, RETIREMENT, NON_RENEWAL, TRANSFER, APPOINTMENT)
PORTAL_TYPES = (ENROLLMENT, RETIREMENT)  # 本人がポータルから請求できる

# 退職証明書の記載事項（労基法22条1項）：(チェックの項目, 文面の項目, 表示名)
RETIREMENT_ITEMS = (
	("show_period", "period_text", "使用期間"),
	("show_job", "job_text", "業務の種類"),
	("show_position", "position_text", "その事業における地位"),
	("show_wage", "wage_text", "賃金"),
	("show_reason", "reason_text", "退職の事由（解雇の場合はその理由を含む）"),
)

ADVANCE_NOTICE_DAYS = 30
ADVANCE_NOTICE_RENEWALS = 3
CLAIM_YEARS = 2


def _date(value):
	return formatdate(value, "yyyy年MM月dd日") if value else ""


def _department(name):
	return (frappe.db.get_value("Department", name, "department_name") or name) if name else ""


def _employee_name(name):
	return frappe.db.get_value("Employee", name, "employee_name") if name else ""


def employee_values(employee):
	"""社員の情報から差し込む値（在籍・退職の証明書）。"""
	emp = frappe.db.get_value(
		"Employee", employee,
		["employee_name", "company", "date_of_joining", "relieving_date", "department", "designation", "reason_for_leaving"],
		as_dict=True,
	)
	values = {
		"date_of_joining": emp.date_of_joining,
		"relieving_date": emp.relieving_date,
		"department_text": _department(emp.department),
		"position_text": emp.designation or "",
	}
	contract = latest_contract(employee)
	if contract and contract.job_category:
		values["job_text"] = frappe.db.get_value("JP Job Category", contract.job_category, "job_name") or ""
	if emp.relieving_date:
		values["period_text"] = f"{_date(emp.date_of_joining)}から{_date(emp.relieving_date)}まで"
		if emp.reason_for_leaving:
			values["reason_text"] = emp.reason_for_leaving
	return values


def latest_contract(employee, fixed_term=None):
	filters = {"employee": employee, "docstatus": 1}
	if fixed_term is not None:
		filters["fixed_term"] = cint(fixed_term)
	rows = frappe.get_all("JP Employment Contract", filters=filters, fields=["*"], order_by="valid_from desc, creation desc", limit=1)
	return rows[0] if rows else None


def advance_notice(contract):
	"""雇止めの予告が必要か（3回以上の更新、または1年を超える継続雇用）と、その根拠の文言。"""
	contracts = frappe.get_all(
		"JP Employment Contract",
		filters={"employee": contract.employee, "docstatus": 1, "fixed_term": 1},
		fields=["contract_start", "change_reason"], order_by="contract_start asc",
	)
	renewals = sum(1 for c in contracts if c.change_reason == "更新")
	first = min((getdate(c.contract_start) for c in contracts if c.contract_start), default=getdate(contract.contract_start))
	continued = date_diff(contract.contract_end, first) + 1
	if renewals >= ADVANCE_NOTICE_RENEWALS:
		return True, _("{0} 回更新している契約").format(renewals)
	if continued > 365:
		return True, _("1 年を超えて継続して雇用している契約（{0} から）").format(_date(first))
	return False, ""


def order_values(order):
	"""発令から作る文面（異動通知書・辞令）。"""
	o = frappe.get_doc("JP Personnel Order", order)
	dept, new_dept = _department(o.current_department), _department(o.new_department)
	lines = []
	if o.order_type == "異動":
		lines.append(f"{new_dept}勤務を命ずる")
		if o.new_designation:
			lines.append(f"{o.new_designation}に任ずる")
	elif o.order_type == "昇格・降格":
		lines.append(f"{o.new_designation}に任ずる")
	elif o.order_type == "上長変更":
		lines.append(f"{_employee_name(o.new_reports_to)}の指揮のもとで勤務することを命ずる")
	elif o.order_type == "兼務":
		lines.append(f"{new_dept}兼務を命ずる")
		if o.new_designation:
			lines.append(f"{new_dept}{o.new_designation}に任ずる")
	elif o.order_type == "兼務解除":
		post_dept = _department(frappe.db.get_value("JP Concurrent Post", o.concurrent_post, "department"))
		lines.append(f"{post_dept}兼務を解く")
	changes = []
	for label, before, after in (
		("所属", dept, new_dept if o.order_type == "異動" else ""),
		("役職", o.current_designation or "", o.new_designation or ""),
		("上長", _employee_name(o.current_reports_to), _employee_name(o.new_reports_to)),
		("勤務地", o.current_branch or "", o.new_branch or ""),
	):
		if after and after != before:
			changes.append(f"{label}：{before or '―'} → {after}")
	if o.order_type == "兼務":
		changes.append(f"兼務：{new_dept}")
	elif o.order_type == "兼務解除":
		changes.append(f"兼務の解除：{post_dept}")
	return {
		"employee": o.employee,
		"effective_date": o.effective_date,
		"order_type": o.order_type,
		"order_text": "\n".join(lines),
		"change_text": "\n".join(changes),
	}


def can_claim_retirement(employee, on=None):
	"""退職証明書を請求できるか（退職日が決まっていて、退職から2年以内）。"""
	relieving = frappe.db.get_value("Employee", employee, "relieving_date")
	if not relieving:
		return False
	return getdate(on or today()) <= add_years(getdate(relieving), CLAIM_YEARS)
