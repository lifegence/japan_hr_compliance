"""残業の事前申請（JP Overtime Request）と、申請と実績の照合。

- 申請する時間：予定の開始・終了の時刻から休憩を引いた時間。終了が開始より前なら翌日にまたがる勤務とみなす。
- 実績：その日の所定外の労働時間（労働時間 − 所定労働時間）。休日はその日の労働時間すべて。
  労働時間と所定労働時間は勤怠の月次集計と同じ方法で求める（summary.day_records）。
- 照合：承認した時間と実績の差。差が許容（既定 15 分）を超えたら「申請超過」、承認済みの申請がないのに
  所定外の労働があれば「申請なし」とする。前日分を毎日照合し、本人と上長に知らせる。
"""

import frappe
from frappe import _
from frappe.utils import add_days, flt, getdate, today

from japan_hr_compliance.jp_leave.utils import employee_user, manager_user, notify

DOCTYPE = "JP Overtime Request"

DRAFT = "下書き"
PENDING = "申請中"
RETURNED = "差戻し"
APPROVED = "承認"
REJECTED = "却下"
CANCELLED = "取消"

OK = "申請どおり"
OVER = "申請超過"
NO_REQUEST = "申請なし"
NOT_APPROVED = "未承認"
TOLERANCE_MINUTES = 15


def day_info(employee, date):
	"""その日の (区分, 所定労働時間, 労働時間)。"""
	from japan_hr_compliance.jp_attendance import summary
	from japan_hr_compliance.jp_hr_core.contract import get_contract_at

	date = getdate(date)
	company = frappe.db.get_value("Employee", employee, "company")
	contract = get_contract_at(employee, date)
	legal_holiday, _week_start = summary.rules(company, contract.workplace if contract else None, date)
	daily_hours = flt(contract.daily_hours) if contract else 8.0
	rec = summary.day_records(employee, date, date, legal_holiday, daily_hours)[date]
	return rec.kind, flt(rec.scheduled), flt(rec.worked)


def actual_extra(employee, date):
	"""その日の所定外の労働時間（実績）。"""
	_kind, scheduled, worked = day_info(employee, date)
	return round(max(0.0, worked - scheduled), 2)


def approved_hours(employee, date):
	rows = frappe.get_all(DOCTYPE, filters={"employee": employee, "work_date": date, "docstatus": 1, "status": APPROVED},
		pluck="planned_hours")
	return round(sum(flt(h) for h in rows), 2)


def judge(approved, actual, has_pending=False, tolerance_minutes=TOLERANCE_MINUTES):
	tolerance = flt(tolerance_minutes) / 60
	if actual <= tolerance and approved <= 0:
		return None
	if approved <= 0:
		return NOT_APPROVED if has_pending else NO_REQUEST
	if actual - approved > tolerance:
		return OVER
	return OK


def tolerance():
	value = frappe.db.get_single_value("JP HR Settings", "overtime_tolerance_minutes")
	return TOLERANCE_MINUTES if value is None else value


def compare(employee, date, tolerance_minutes=None):
	"""(承認した時間, 実績, 差, 判定)。"""
	approved = approved_hours(employee, date)
	actual = actual_extra(employee, date)
	pending = bool(frappe.db.exists(DOCTYPE, {"employee": employee, "work_date": date, "docstatus": 0, "status": PENDING}))
	minutes = tolerance() if tolerance_minutes is None else tolerance_minutes
	return approved, actual, round(actual - approved, 2), judge(approved, actual, pending, minutes)


def check_day(date=None, employees=None):
	"""前日（または指定日）の申請と実績を照合し、差のある人を本人と上長に知らせる。照合した結果の一覧を返す。"""
	date = getdate(date or add_days(today(), -1))
	if employees is None:
		employees = frappe.get_all("Employee", filters={"status": "Active", "date_of_joining": ("<=", date)}, pluck="name")
	results = []
	for employee in employees:
		approved, actual, _diff, result = compare(employee, date)
		if result not in (OVER, NO_REQUEST, NOT_APPROVED):
			continue
		results.append(frappe._dict(employee=employee, approved=approved, actual=actual, result=result))
		subject = _("残業の申請と実績の差（{0}）：{1}　承認 {2} 時間・実績 {3} 時間").format(
			date, _(result), approved, actual)
		notify([employee_user(employee), manager_user(employee)], subject, "Employee", employee, subject)
	return results


def daily():
	"""日次：前日分の照合（人事の設定で有効にしたときだけ）。"""
	if frappe.db.get_single_value("JP HR Settings", "overtime_request_check"):
		check_day()
