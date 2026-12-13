"""従業員ポータルの証明書の画面。在籍証明書・退職証明書を請求し、交付された証明書・通知書を受け取る。"""

import frappe
from frappe import _

from japan_hr_compliance.jp_hr_core import certificate as cert
from japan_hr_compliance.jp_hr_core.consent import employee_for_session_including_left

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.throw(_("ログインしてください。"), frappe.PermissionError)
	employee = employee_for_session_including_left()
	emp = frappe.db.get_value("Employee", employee, ["employee_name", "status"], as_dict=True)
	context.title = _("証明書・通知書")
	context.employee_name = emp.employee_name
	context.can_request_enrollment = emp.status != "Left"
	context.can_request_retirement = cert.can_claim_retirement(employee)
	context.retirement_items = [(show, label) for show, _text, label in cert.RETIREMENT_ITEMS]
	# 交付済み（確定）は PDF を受け取れる。下書きは「請求中」として見せる
	context.issued = frappe.get_all(
		"JP HR Certificate", filters={"employee": employee, "docstatus": 1},
		fields=["name", "certificate_type", "issue_date", "pdf", "method"], order_by="issue_date desc, creation desc",
	)
	context.pending = frappe.get_all(
		"JP HR Certificate", filters={"employee": employee, "docstatus": 0, "requested_by_employee": 1},
		fields=["certificate_type", "requested_on"], order_by="requested_on desc",
	)
	return context
