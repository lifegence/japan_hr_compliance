"""健康診断の受診対象者（常時使用する労働者）と、次の期限・案内の状況。"""

from frappe import _

from japan_hr_compliance.jp_health.common import checkup_targets


def execute(filters=None):
	f = filters or {}
	rows = checkup_targets(f.get("company"), f.get("on_date"), f.get("workplace"), bool(f.get("only_due")))
	columns = [
		{"fieldname": "employee", "label": _("従業員"), "fieldtype": "Link", "options": "Employee", "width": 130},
		{"fieldname": "employee_name", "label": _("氏名"), "fieldtype": "Data", "width": 130},
		{"fieldname": "workplace", "label": _("事業場"), "fieldtype": "Link", "options": "JP Workplace", "width": 140},
		{"fieldname": "last_checkup_date", "label": _("前回の健診"), "fieldtype": "Date", "width": 105},
		{"fieldname": "next_type", "label": _("次の健康診断"), "fieldtype": "Data", "width": 170},
		{"fieldname": "due_date", "label": _("期限"), "fieldtype": "Date", "width": 105},
		{"fieldname": "state", "label": _("状況"), "fieldtype": "Data", "width": 90},
		{"fieldname": "planned", "label": _("予定の記録"), "fieldtype": "Link", "options": "JP Health Checkup", "width": 140},
		{"fieldname": "scheduled_date", "label": _("受診予定日"), "fieldtype": "Date", "width": 105},
		{"fieldname": "last_reminded_on", "label": _("最後の案内・督促"), "fieldtype": "Date", "width": 120},
		{"fieldname": "reminder_count", "label": _("回数"), "fieldtype": "Int", "width": 60},
	]
	return columns, rows
