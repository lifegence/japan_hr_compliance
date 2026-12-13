"""残業の申請と実績：日ごとに、承認した時間と実績（所定外の労働時間）の差を出す。

承認済みの申請がある日と、所定外の労働があった日を対象にする。判定は「申請どおり」「申請超過」「申請なし」「未承認」。
"""

import frappe
from frappe import _
from frappe.utils import add_days, getdate

from japan_hr_compliance.jp_attendance import overtime_request as ot


def execute(filters=None):
	filters = frappe._dict(filters or {})
	start, end = getdate(filters.from_date), getdate(filters.to_date)
	if (end - start).days > 62:
		frappe.throw(_("期間は 2 か月以内にしてください。"))
	emp_filters = {"company": filters.company, "status": "Active"}
	if filters.department:
		emp_filters["department"] = filters.department
	if filters.employee:
		emp_filters["name"] = filters.employee
	minutes = ot.tolerance() if filters.tolerance in (None, "") else int(filters.tolerance)
	rows = []
	for emp in frappe.get_all("Employee", filters=emp_filters, fields=["name", "employee_name", "department"], order_by="name"):
		d = start
		while d <= end:
			approved, actual, diff, result = ot.compare(emp.name, d, minutes)
			if result and (not filters.only_issues or result != ot.OK):
				rows.append({"date": d, "employee": emp.name, "employee_name": emp.employee_name, "department": emp.department,
					"approved": approved, "actual": actual, "diff": diff, "result": _(result)})
			d = add_days(d, 1)
	return columns(), rows


def columns():
	return [
		{"fieldname": "date", "label": _("日付"), "fieldtype": "Date", "width": 100},
		{"fieldname": "employee", "label": _("従業員"), "fieldtype": "Link", "options": "Employee", "width": 120},
		{"fieldname": "employee_name", "label": _("氏名"), "fieldtype": "Data", "width": 120},
		{"fieldname": "department", "label": _("部署"), "fieldtype": "Link", "options": "Department", "width": 140},
		{"fieldname": "approved", "label": _("承認した時間"), "fieldtype": "Float", "precision": 2, "width": 110},
		{"fieldname": "actual", "label": _("実績（所定外）"), "fieldtype": "Float", "precision": 2, "width": 110},
		{"fieldname": "diff", "label": _("差"), "fieldtype": "Float", "precision": 2, "width": 80},
		{"fieldname": "result", "label": _("判定"), "fieldtype": "Data", "width": 100},
	]
