"""労働時間の月次集計（JP Attendance Summary）の計算。

日の区分
- 所定労働日：会社カレンダー（Holiday List）にない日
- 法定休日：36 協定に定めた曜日（協定がなければ日曜）
- 所定休日：法定休日以外の休日
所定労働時間：その日のシフト（Shift Assignment の Shift Type の始業〜終業から休憩を引いた時間）。
シフトがなければ雇用契約の 1 日の所定労働時間。休日は 0。

時間外労働の計算は制度ごと（calc.py）
- 通常・その他：1 日 8 時間・週 40 時間
- 1 か月単位の変形労働時間制：暦の月を変形期間とする 3 段階（日・週・期間）
- 1 年単位の変形労働時間制：雇用契約の起算日と月数で決まる対象期間の 3 段階。期間の超過は対象期間の最終月に計上する
- フレックスタイム制：清算期間（1〜3 か月）。1 か月を超えるときは各月の週平均 50 時間と、最終月の総枠の超過
"""

from datetime import datetime, time, timedelta

import frappe
from frappe import _
from frappe.utils import add_days, add_months, flt, get_datetime, getdate, to_timedelta

from japan_hr_compliance.jp_attendance import alerts, calc
from japan_hr_compliance.jp_attendance.doctype.jp_overtime_agreement.jp_overtime_agreement import WEEKDAYS, agreement_for
from japan_hr_compliance.jp_hr_core.contract import get_contract_at
from japan_hr_compliance.jp_leave.utils import today_

NORMAL = "通常"
MONTHLY_VARIABLE = "1か月単位の変形労働時間制"
YEARLY_VARIABLE = "1年単位の変形労働時間制"
FLEX = "フレックスタイム制"

DAY_WORK = "所定労働日"
DAY_HOLIDAY = "所定休日"
DAY_LEGAL = "法定休日"


def month_bounds(month):
	start = getdate(month).replace(day=1)
	return start, add_days(add_months(start, 1), -1)


def rules(company, workplace, on_date):
	"""(法定休日の曜日, 週の起算日)。36 協定の定め。なければ日曜・日曜。"""
	agreement = agreement_for(company, workplace, on_date)
	if agreement:
		return agreement.legal_holiday_index, agreement.week_start_index
	return WEEKDAYS.index("日曜"), WEEKDAYS.index("日曜")


def holiday_dates(employee, start, end):
	from japan_hr_compliance.jp_leave.attendance_source import NoCalendar
	from japan_hr_compliance.jp_leave.attendance_source import holiday_dates as _holidays

	try:
		return _holidays(employee, start, end)
	except NoCalendar:
		return set()


def shift_hours(employee, start, end):
	"""{日付: シフトの所定労働時間}。"""
	rows = frappe.get_all("Shift Assignment", filters={"employee": employee, "docstatus": 1, "status": "Active",
		"start_date": ("<=", end)}, fields=["shift_type", "start_date", "end_date"])
	out = {}
	for r in rows:
		st = frappe.get_cached_value("Shift Type", r.shift_type, ["start_time", "end_time", "jp_break_minutes"], as_dict=True)
		if not st or st.start_time is None or st.end_time is None:
			continue
		length = (to_timedelta(st.end_time) - to_timedelta(st.start_time)).total_seconds() / 3600
		if length <= 0:
			length += 24
		hours = max(0.0, length - flt(st.jp_break_minutes) / 60)
		d = max(getdate(r.start_date), getdate(start))
		last = min(getdate(r.end_date), getdate(end)) if r.end_date else getdate(end)
		while d <= last:
			out[d] = hours
			d += timedelta(days=1)
	return out


def day_records(employee, start, end, legal_holiday, daily_hours):
	"""{日付: dict(区分, 所定, 労働, 始業, 終業, 勤怠)}。"""
	start, end = getdate(start), getdate(end)
	holidays = holiday_dates(employee, start, end)
	shifts = shift_hours(employee, start, end)
	worked = alerts.worked_hours(employee, start, end)
	att = alerts.attendances(employee, start, end)
	logs = alerts.checkins(employee, start, end)
	out = {}
	d = start
	while d <= end:
		if d.weekday() == legal_holiday:
			kind = DAY_LEGAL
		elif d in holidays:
			kind = DAY_HOLIDAY
		else:
			kind = DAY_WORK
		scheduled = shifts.get(d, flt(daily_hours)) if kind == DAY_WORK else 0.0
		first_in, last_out = alerts.span(logs.get(d, []))
		a = att.get(d)
		if a:
			first_in = first_in or (get_datetime(a.in_time) if a.in_time else None)
			last_out = last_out or (get_datetime(a.out_time) if a.out_time else None)
		out[d] = frappe._dict(kind=kind, scheduled=scheduled, worked=flt(worked.get(d)), start=first_in, end=last_out,
			status=a.status if a else None)
		d += timedelta(days=1)
	return out


def period_of(contract, month_start):
	"""1 年単位の変形労働時間制・フレックスタイム制の、month_start を含む期間 (開始, 終了)。"""
	base = getdate(contract.working_period_start or month_start)
	months = int(contract.working_period_months or 1)
	start = base
	while add_months(start, months) <= month_start:
		start = getdate(add_months(start, months))
	while start > month_start:
		start = getdate(add_months(start, -months))
	return start, add_days(add_months(start, months), -1)


def overtime_by_day(contract, employee, month_start, month_end, legal_holiday, week_start, daily_hours, notes):
	"""当月の {日付: 時間外}（週・期間の時間外は週の最終日・期間の末日に計上）。"""
	system = (contract.working_time_system if contract else None) or NORMAL
	if system == MONTHLY_VARIABLE:
		recs = day_records(employee, month_start, month_end, legal_holiday, daily_hours)
		days = {d: (r.worked, r.scheduled, r.kind == DAY_LEGAL) for d, r in recs.items()}
		day_ot, week_ot, period_ot = calc.variable_overtime(days, month_start, month_end, week_start)
		out = dict(day_ot)
		for d, v in week_ot.items():
			out[d] = out.get(d, 0) + v
		out[month_end] = out.get(month_end, 0) + period_ot
		return out
	if system == YEARLY_VARIABLE:
		p_start, p_end = period_of(contract, month_start)
		recs = day_records(employee, p_start, min(p_end, month_end), legal_holiday, daily_hours)
		days = {d: (r.worked, r.scheduled, r.kind == DAY_LEGAL) for d, r in recs.items()}
		if month_end < p_end:
			# 期間の残りの日の所定は、週の判定に必要な範囲で現在の所定を使う（実績は 0）
			more = day_records(employee, add_days(month_end, 1), min(p_end, add_days(month_end, 7)), legal_holiday, daily_hours)
			days.update({d: (0.0, r.scheduled, r.kind == DAY_LEGAL) for d, r in more.items()})
		day_ot, week_ot, period_ot = calc.variable_overtime(days, p_start, p_end, week_start)
		out = {d: v for d, v in day_ot.items() if month_start <= d <= month_end}
		for d, v in week_ot.items():
			if month_start <= d <= month_end:
				out[d] = out.get(d, 0) + v
		if p_end <= month_end:
			out[p_end] = out.get(p_end, 0) + period_ot
		else:
			notes.append(_("1 年単位の変形労働時間制：対象期間（{0}〜{1}）の総枠の超過は、最終月に計上します。").format(p_start, p_end))
		return out
	if system == FLEX:
		p_start, p_end = period_of(contract, month_start)
		months = int(contract.working_period_months or 1)
		monthly = []
		m = p_start
		while m <= month_start:
			ms, me = month_bounds(m)
			recs = day_records(employee, ms, me, legal_holiday, daily_hours)
			monthly.append((ms.year, ms.month, sum(r.worked for r in recs.values() if r.kind != DAY_LEGAL)))
			m = getdate(add_months(m, 1))
		ot = calc.flex_period_overtime(monthly, months).get((month_start.year, month_start.month), 0.0)
		if months > 1 and p_end > month_end:
			notes.append(_("フレックスタイム制：清算期間（{0}〜{1}）の総枠の超過は、最終月に計上します。").format(p_start, p_end))
		return {month_end: ot}
	recs = day_records(employee, calc.week_start_of(month_start, week_start), month_end, legal_holiday, daily_hours)
	daily = calc.daily_overtime({d: r.worked for d, r in recs.items() if r.kind != DAY_LEGAL}, legal_holiday, week_start)
	return {d: v[0] for d, v in daily.items() if month_start <= d <= month_end}


def build(employee, month):
	"""月次集計の値（JP Attendance Summary の項目と days の行）。"""
	month_start, month_end = month_bounds(month)
	emp = frappe.db.get_value("Employee", employee, ["company", "date_of_joining", "relieving_date"], as_dict=True)
	contract = get_contract_at(employee, month_end) or get_contract_at(employee, month_start)
	workplace = contract.workplace if contract else None
	legal_holiday, week_start = rules(emp.company, workplace, month_end)
	daily_hours = flt(contract.daily_hours) if contract else 8.0
	from_date = max(month_start, getdate(emp.date_of_joining)) if emp.date_of_joining else month_start
	to_date = min(month_end, getdate(emp.relieving_date)) if emp.relieving_date else month_end
	notes = []
	recs = day_records(employee, month_start, month_end, legal_holiday, daily_hours)
	ot = overtime_by_day(contract, employee, month_start, month_end, legal_holiday, week_start, daily_hours, notes)
	leave_days = absent_days = 0.0
	rows = []
	for d, r in sorted(recs.items()):
		if d < from_date or d > to_date:
			continue
		night = calc.night_hours(r.start, r.end) if r.worked else 0.0
		if r.status == "On Leave":
			leave_days += 1
		elif r.status == "Half Day":
			leave_days += 0.5
		elif r.status == "Absent" and r.kind == DAY_WORK:
			absent_days += 1
		rows.append(frappe._dict(date=d, day_type=r.kind, attendance=_(r.status) if r.status else "", start_time=r.start,
			end_time=r.end, scheduled=r.scheduled, worked=r.worked, overtime=round(flt(ot.get(d)), 2), night=round(night, 2),
			holiday=r.worked if r.kind == DAY_LEGAL else 0.0, note=""))
	# 月末に計上する週・期間の時間外（退職日の後などで行がない日の分も含める）
	carried = sum(v for d, v in ot.items() if not (from_date <= d <= to_date))
	if rows and carried:
		rows[-1].overtime = round(rows[-1].overtime + carried, 2)
	total = sum(r.worked for r in rows if r.day_type != DAY_LEGAL)
	scheduled = sum(r.scheduled for r in rows)
	overtime = sum(r.overtime for r in rows)
	system = (contract.working_time_system if contract else None) or NORMAL
	if system == FLEX:
		# フレックスタイム制は日ごとの所定がないため、月の所定の総労働時間と比べる
		beyond = max(0.0, total - scheduled)
	else:
		beyond = sum(max(0.0, r.worked - r.scheduled) for r in rows if r.day_type != DAY_LEGAL)
	within_legal = max(0.0, beyond - overtime)
	missing = alerts.missing_punches(employee, from_date, min(to_date, add_days(today_(), -1)), emp.date_of_joining)
	for d, text in missing:
		for r in rows:
			if r.date == d:
				r.note = text
	if system == "その他":
		notes.append(_("労働時間制度が「その他」のため、1 日 8 時間・週 40 時間で計算しました。"))
	return frappe._dict(
		company=emp.company, from_date=from_date, to_date=to_date, working_time_system=system,
		scheduled_days=sum(1 for r in rows if r.day_type == DAY_WORK),
		worked_days=sum(1 for r in rows if r.worked > 0),
		holiday_worked_days=sum(1 for r in rows if r.worked > 0 and r.day_type != DAY_WORK),
		leave_days=leave_days, absent_days=absent_days, missing_punch_days=len(missing),
		total_hours=round(total + sum(r.holiday for r in rows), 2), scheduled_hours=round(scheduled, 2),
		regular_hours=round(max(0.0, total - within_legal - overtime), 2), within_legal_hours=round(within_legal, 2),
		overtime_hours=round(overtime, 2), over60_hours=round(max(0.0, overtime - calc.OVER_60), 2),
		night_hours=round(sum(r.night for r in rows), 2), legal_holiday_hours=round(sum(r.holiday for r in rows), 2),
		nonlegal_holiday_hours=round(sum(r.worked for r in rows if r.day_type == DAY_HOLIDAY), 2),
		days=rows, notes="\n".join(notes),
	)


# --- 締めの確定と、勤怠の変更の制限 ----------------------------------------------------------------------
SUMMARY = "JP Attendance Summary"


def closed_summary(employee, d):
	"""その日を含む確定済みの月次集計。"""
	if not employee or not d:
		return None
	start, _end = month_bounds(getdate(d))
	return frappe.db.get_value(SUMMARY, {"employee": employee, "month": start, "docstatus": 1}, "name")


def deny_closed_attendance(doc, method=None):
	"""Attendance の validate・before_cancel：締めた月の勤怠は変えられない。"""
	name = closed_summary(doc.employee, doc.attendance_date)
	if name:
		frappe.throw(_("{0} の勤怠は締め確定済み（{1}）のため変更できません。締めを取り消してから直してください。").format(
			getdate(doc.attendance_date).strftime("%Y-%m"), name))


def deny_closed_checkin(doc, method=None):
	"""Employee Checkin の validate・on_trash：締めた月の打刻は追加・変更できない。"""
	if doc.time:
		name = closed_summary(doc.employee, get_datetime(doc.time).date())
		if name:
			frappe.throw(_("{0} の勤怠は締め確定済み（{1}）のため打刻を追加・変更できません。").format(
				get_datetime(doc.time).strftime("%Y-%m"), name))


# --- 給与計算への受け渡し -------------------------------------------------------------------------------
SLIP_FIELDS = {
	"jp_overtime_hours": "overtime_hours",
	"jp_over60_hours": "over60_hours",
	"jp_night_hours": "night_hours",
	"jp_legal_holiday_hours": "legal_holiday_hours",
	"jp_nonlegal_holiday_hours": "nonlegal_holiday_hours",
	"jp_within_legal_hours": "within_legal_hours",
	"jp_absent_days": "absent_days",
}


def set_salary_slip_hours(doc, method=None):
	"""Salary Slip の before_validate：給与の期間に当たる確定済みの月次集計の時間を写す。

	給与構造の計算式で jp_overtime_hours などを使える（例：base / 160 * 1.25 * jp_overtime_hours）。
	"""
	if not doc.employee or not doc.start_date or not doc.end_date:
		return
	rows = frappe.get_all(SUMMARY, filters={"employee": doc.employee, "docstatus": 1,
		"month": ("between", [month_bounds(doc.start_date)[0], doc.end_date])}, fields=["name", *SLIP_FIELDS.values()])
	doc.jp_attendance_summary = ", ".join(r.name for r in rows) or None
	for slip_field, field in SLIP_FIELDS.items():
		doc.set(slip_field, round(sum(flt(r[field]) for r in rows), 2))


@frappe.whitelist()
def make_summaries(company, month, employees=None):
	"""会社の在籍者の月次集計を下書きで作る（既にあれば作り直さない）。作った件数を返す。"""
	frappe.has_permission(SUMMARY, "create", throw=True)
	month_start, month_end = month_bounds(month)
	filters = {"company": company, "date_of_joining": ("<=", month_end)}
	if employees:
		filters["name"] = ("in", frappe.parse_json(employees) if isinstance(employees, str) else employees)
	created = 0
	for e in frappe.get_all("Employee", filters=filters, fields=["name", "relieving_date"]):
		if e.relieving_date and getdate(e.relieving_date) < month_start:
			continue
		if frappe.db.exists(SUMMARY, {"employee": e.name, "month": month_start, "docstatus": ("<", 2)}):
			continue
		frappe.get_doc({"doctype": SUMMARY, "employee": e.name, "company": company, "month": month_start}).insert()
		created += 1
	return created


def validate_contract(doc, method=None):
	"""JP Employment Contract の validate：変形期間・清算期間の月数の範囲。"""
	system = doc.working_time_system
	months = int(doc.working_period_months or 0)
	if system == YEARLY_VARIABLE and not 1 <= months <= 12:
		frappe.throw(_("1 年単位の変形労働時間制の対象期間は 1〜12 か月にしてください。"))
	if system == FLEX and not 1 <= months <= 3:
		frappe.throw(_("フレックスタイム制の清算期間は 1〜3 か月にしてください。"))
	if system == MONTHLY_VARIABLE:
		doc.working_period_months = 1
	if system in (NORMAL, "その他"):
		doc.working_period_start = None
		doc.working_period_months = None
