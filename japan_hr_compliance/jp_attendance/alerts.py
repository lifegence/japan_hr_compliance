"""勤怠の警告：36 協定・法定の上限への接近と超過、未打刻、勤務間インターバルの不足（日次）。

労働時間の元データは hrms の Attendance（確定済み）と Employee Checkin（打刻）。
- 1 日の労働時間：Attendance の労働時間（working_hours）。ない日は出勤・退勤の時刻の差から法定の休憩を引く。
- 月は暦の月で数える。協定の年は有効期間の開始日を含む月から数える。
- 日をまたぐ勤務（夜勤）は、打刻の日付で分けて数える。
"""

from datetime import datetime, time, timedelta

import frappe
from frappe import _
from frappe.utils import add_days, add_months, flt, get_datetime, getdate, today

from japan_hr_compliance.jp_attendance import calc
from japan_hr_compliance.jp_attendance.doctype.jp_overtime_agreement.jp_overtime_agreement import agreement_for
from japan_hr_compliance.jp_hr_core.contract import get_contract_at
from japan_hr_compliance.jp_leave.utils import employee_user, hr_recipients, manager_user, notify

ALERT = "JP Attendance Alert"
WORKED = ("Present", "Half Day", "Work From Home")
T_MISSING = "未打刻"
T_INTERVAL = "勤務間インターバル"
LEVEL_CHECK = "要確認"
VARIABLE_SYSTEMS = ("1か月単位の変形労働時間制", "1年単位の変形労働時間制", "フレックスタイム制")
RANK = {calc.LEVEL_NOTICE: 1, calc.LEVEL_PROJECTED: 2, calc.LEVEL_EXCEEDED: 3, LEVEL_CHECK: 1}


# --- 元データ ----------------------------------------------------------------------------------------
def checkins(employee, start, end):
	"""{日付: [(時刻, IN/OUT/空)]}。"""
	rows = frappe.get_all("Employee Checkin", filters={"employee": employee,
		"time": ("between", [datetime.combine(getdate(start), time.min), datetime.combine(getdate(end), time.max)])},
		fields=["time", "log_type"], order_by="time")
	out = {}
	for r in rows:
		t = get_datetime(r.time)
		out.setdefault(t.date(), []).append((t, r.log_type or ""))
	return out


def attendances(employee, start, end):
	rows = frappe.get_all("Attendance", filters={"employee": employee, "docstatus": 1,
		"attendance_date": ("between", [getdate(start), getdate(end)])},
		fields=["attendance_date", "status", "working_hours", "in_time", "out_time"])
	return {getdate(r.attendance_date): r for r in rows}


def span(logs):
	"""打刻の (最初の出勤, 最後の退勤)。種別のない打刻は最初を出勤、最後を退勤とみなす。"""
	ins = [t for t, kind in logs if kind != "OUT"]
	outs = [t for t, kind in logs if kind != "IN"]
	first_in = ins[0] if ins else None
	last_out = outs[-1] if outs else None
	if first_in and last_out and last_out <= first_in:
		last_out = None
	return first_in, last_out


def worked_hours(employee, start, end):
	"""{日付: 労働時間}。"""
	att = attendances(employee, start, end)
	logs = checkins(employee, start, end)
	hours = {}
	for d in sorted(set(att) | set(logs)):
		a = att.get(d)
		if a and a.status not in WORKED:
			continue
		if a and flt(a.working_hours) > 0:
			hours[d] = flt(a.working_hours)
			continue
		first_in, last_out = (get_datetime(a.in_time) if a and a.in_time else None, get_datetime(a.out_time) if a and a.out_time else None)
		if not (first_in and last_out) and d in logs:
			first_in, last_out = span(logs[d])
		if first_in and last_out:
			length = (last_out - first_in).total_seconds() / 3600
			hours[d] = max(0.0, length - calc.statutory_break(length))
	return hours


# --- 月ごとの時間外・休日労働 ------------------------------------------------------------------------------
def month_range(year, month):
	start = datetime(year, month, 1).date()
	return start, add_days(add_months(start, 1), -1)


def month_hours(employee, agreement, year, month, until=None, contract=None):
	"""(時間外労働, 休日労働)。until を渡すとその日まで（当月の途中）。

	変形労働時間制・フレックスタイム制は、月次集計と同じ計算（summary.overtime_by_day）で時間外を求める。
	"""
	start, end = month_range(year, month)
	end = min(end, getdate(until)) if until else end
	if end < start:
		return 0.0, 0.0
	if contract and contract.working_time_system in VARIABLE_SYSTEMS:
		from japan_hr_compliance.jp_attendance import summary

		month_end = month_range(year, month)[1]
		ot = summary.overtime_by_day(contract, employee, start, month_end, agreement.legal_holiday_index,
			agreement.week_start_index, flt(contract.daily_hours), [])
		hol = sum(h for d, h in worked_hours(employee, start, end).items() if d.weekday() == agreement.legal_holiday_index)
		return round(sum(v for d, v in ot.items() if d <= end), 2), round(hol, 2)
	from_ = calc.week_start_of(start, agreement.week_start_index)
	daily = calc.daily_overtime(worked_hours(employee, from_, end), agreement.legal_holiday_index, agreement.week_start_index)
	ot = sum(v[0] for d, v in daily.items() if start <= d <= end)
	hol = sum(v[1] for d, v in daily.items() if start <= d <= end)
	return round(ot, 2), round(hol, 2)


def scheduled_days(employee, start, end):
	from japan_hr_compliance.jp_leave.attendance_source import NoCalendar, scheduled_days as _scheduled

	try:
		return _scheduled(employee, start, end)
	except NoCalendar:
		return [getdate(start) + timedelta(days=i) for i in range((getdate(end) - getdate(start)).days + 1)]


def month_status(employee, agreement, as_of, contract=None):
	"""as_of の前日までの実績で、当月の状況（実績・見込み・照合結果）を作る。"""
	as_of = getdate(as_of)
	upto = add_days(as_of, -1)
	cur = calc.month_key(upto)
	year_start = getdate(agreement.valid_from)
	year_months = []
	m = (year_start.year, year_start.month)
	while m <= cur:
		year_months.append(m)
		m = (m[0] + (m[1] == 12), m[1] % 12 + 1)
	months = {}
	for ym in set(year_months) | set(calc.months_back(*cur, 6)):
		months[ym] = month_hours(employee, agreement, *ym, until=upto if ym == cur else None, contract=contract)
	start, end = month_range(*cur)
	elapsed = len([d for d in scheduled_days(employee, start, upto)])
	total = len(scheduled_days(employee, start, end))
	ot, hol = months[cur]
	projected = (calc.project(ot, elapsed, total), calc.project(hol, elapsed, total)) if upto < end else None
	status = calc.MonthStatus(current=cur, months=months, year_months=year_months, projected=projected)
	calc.check(agreement.to_calc(), status)
	return status


# --- 未打刻・勤務間インターバル ---------------------------------------------------------------------------
def on_leave(employee, d):
	return frappe.db.exists("Leave Application", {"employee": employee, "docstatus": 1, "status": "Approved",
		"from_date": ("<=", d), "to_date": (">=", d)})


def missing_punches(employee, start, end, joining=None):
	"""[(日付, 内容)]。所定労働日で、打刻がない・出勤か退勤の一方がない日。"""
	start, end = getdate(start), getdate(end)
	if joining:
		start = max(start, getdate(joining))
	if end < start:
		return []
	att = attendances(employee, start, end)
	logs = checkins(employee, start, end)
	out = []
	for d in scheduled_days(employee, start, end):
		a = att.get(d)
		if a and a.status not in WORKED:
			continue
		day_logs = logs.get(d, [])
		if not day_logs and not (a and (a.in_time or flt(a.working_hours))):
			if not a and not on_leave(employee, d):
				out.append((d, _("出勤・退勤の打刻がありません")))
			continue
		first_in, last_out = span(day_logs)
		if a and a.in_time:
			first_in = first_in or get_datetime(a.in_time)
		if a and a.out_time:
			last_out = last_out or get_datetime(a.out_time)
		if a and flt(a.working_hours) > 0 and not day_logs:
			continue
		if not first_in:
			out.append((d, _("出勤の打刻がありません")))
		elif not last_out:
			out.append((d, _("退勤の打刻がありません")))
	return out


def short_intervals(employee, start, end, hours):
	"""[(日付, 休息の時間)]。前日の終業から当日の始業までが hours に満たない日。"""
	if not hours:
		return []
	start, end = getdate(start), getdate(end)
	prev_start = add_days(start, -1)
	logs = checkins(employee, prev_start, end)
	att = attendances(employee, prev_start, end)

	def times(d):
		first_in, last_out = span(logs.get(d, []))
		a = att.get(d)
		if a:
			first_in = first_in or (get_datetime(a.in_time) if a.in_time else None)
			last_out = last_out or (get_datetime(a.out_time) if a.out_time else None)
		return first_in, last_out

	out = []
	d = start
	while d <= end:
		_prev_in, prev_out = times(add_days(d, -1))
		cur_in, _cur_out = times(d)
		if prev_out and cur_in:
			rest = (cur_in - prev_out).total_seconds() / 3600
			if rest < flt(hours):
				out.append((d, round(rest, 2)))
		d = add_days(d, 1)
	return out


# --- 警告の記録と通知 -----------------------------------------------------------------------------------
def recipients(employee, agreement):
	users = []
	if agreement.notify_employee:
		users.append(employee_user(employee))
	if agreement.notify_manager:
		users.append(manager_user(employee))
	if agreement.notify_hr:
		users += hr_recipients()
	return users


def raise_alert(emp, agreement, alert_type, level, period, message, value=None, limit=None, target_date=None):
	"""同じ従業員・種類・対象で、同じか上の段階の警告がまだなければ記録して通知する。"""
	existing = frappe.get_all(ALERT, filters={"employee": emp.name, "alert_type": alert_type, "period": period}, pluck="level")
	if any(RANK.get(level_, 0) >= RANK[level] for level_ in existing):
		return None
	doc = frappe.get_doc({
		"doctype": ALERT, "employee": emp.name, "employee_name": emp.employee_name, "company": emp.company,
		"workplace": agreement.workplace or get_workplace(emp.name, target_date), "alert_type": alert_type, "level": level,
		"period": period, "target_date": target_date, "value": value, "limit": limit, "agreement": agreement.name,
		"message": message,
	})
	doc.insert(ignore_permissions=True)
	subject = _("【勤怠・{0}】{1}：{2}").format(level, emp.employee_name, message)
	sent = notify(recipients(emp.name, agreement), subject, ALERT, doc.name, subject)
	doc.db_set("notified_to", ", ".join(sent) or _("（通知先なし）"), update_modified=False)
	return doc


def get_workplace(employee, on_date):
	contract = get_contract_at(employee, on_date or today())
	return contract.workplace if contract else None


def limit_message(f, period):
	unit = _("回") if f.type == calc.T_SPECIAL_COUNT else _("時間")
	kind = _("月末の見込み") if f.projected else _("実績")
	return _("{0} {1}：{2} {3}{4}（上限 {5}{4}）").format(period, f.type, kind, f.value, unit, f.limit)


def check_employee(emp, as_of):
	"""1 人分の確認。作った警告の一覧を返す。"""
	as_of = getdate(as_of)
	upto = add_days(as_of, -1)
	contract = get_contract_at(emp.name, upto)
	workplace = contract.workplace if contract else None
	agreement = agreement_for(emp.company, workplace, upto)
	if not agreement:
		return []
	created = []
	# 管理監督者は労働時間の上限の対象外。打刻とインターバルは健康管理のため確かめる
	if not (contract and contract.is_manager):
		status = month_status(emp.name, agreement, as_of, contract=contract)
		period = "{0}-{1:02d}".format(*status.current)
		for f in status.findings:
			doc = raise_alert(emp, agreement, f.type, f.level, period, limit_message(f, period), f.value, f.limit,
				target_date=datetime(*status.current, 1).date())
			if doc:
				created.append(doc)
	days = int(agreement.missing_punch_days or 0)
	if days:
		for d, text in missing_punches(emp.name, add_days(as_of, -days), upto, emp.date_of_joining):
			doc = raise_alert(emp, agreement, T_MISSING, LEVEL_CHECK, str(d), _("{0}：{1}").format(d, text), target_date=d)
			if doc:
				created.append(doc)
		for d, rest in short_intervals(emp.name, add_days(as_of, -days), upto, agreement.interval_hours):
			doc = raise_alert(emp, agreement, T_INTERVAL, LEVEL_CHECK, str(d),
				_("{0}：前日の終業から {1} 時間で始業しています（{2} 時間未満）").format(d, rest, agreement.interval_hours),
				value=rest, limit=flt(agreement.interval_hours), target_date=d)
			if doc:
				created.append(doc)
	return created


def run(as_of=None, employees=None):
	"""日次の確認（scheduler）。as_of の前日までの勤怠で確かめる。"""
	as_of = getdate(as_of or today())
	filters = {"status": "Active"}
	if employees:
		filters["name"] = ("in", employees)
	created = []
	for emp in frappe.get_all("Employee", filters=filters, fields=["name", "employee_name", "company", "date_of_joining"]):
		try:
			created += check_employee(emp, as_of)
		except Exception:
			if frappe.flags.in_test:
				raise
			frappe.log_error(title=_("勤怠の警告の確認に失敗しました：{0}").format(emp.name))
	return created
