"""36 協定・時間外労働の上限、未打刻、勤務間インターバルの警告（JP Attendance）。"""

from datetime import date, datetime, timedelta

import frappe
from frappe.tests import UnitTestCase
from frappe.utils import now_datetime

from japan_hr_compliance.jp_attendance import alerts, calc
from japan_hr_compliance.jp_attendance.report.jp_overtime_status import jp_overtime_status as report
from japan_hr_compliance.tests import fixtures as fx
from japan_hr_compliance.tests import leave_fixtures as lf
from japan_hr_compliance.tests.base import JPHRTestCase

SUN = 6
D = date


class TestOvertimeCalc(UnitTestCase):
	def test_daily_excess(self):
		# 2027-05-03（月）〜07（金）に 9 時間ずつ：1 日 8 時間を超えた 1 時間 × 5
		hours = {D(2027, 5, 3) + timedelta(days=i): 9 for i in range(5)}
		res = calc.daily_overtime(hours, legal_holiday=SUN, week_start=SUN)
		self.assertEqual(sum(v[0] for v in res.values()), 5)

	def test_weekly_excess(self):
		# 月〜土に 8 時間ずつ：土曜の 8 時間が週 40 時間を超える
		hours = {D(2027, 5, 3) + timedelta(days=i): 8 for i in range(6)}
		res = calc.daily_overtime(hours, legal_holiday=SUN, week_start=SUN)
		self.assertEqual(res[D(2027, 5, 8)], (8, 0))
		self.assertEqual(sum(v[0] for v in res.values()), 8)

	def test_daily_excess_not_counted_twice_in_week(self):
		# 月〜金に 10 時間（1 日の超過 2 時間 × 5）、土曜 3 時間：週の所定内は 40＋3 → 3 時間が週の超過
		hours = {D(2027, 5, 3) + timedelta(days=i): 10 for i in range(5)}
		hours[D(2027, 5, 8)] = 3
		res = calc.daily_overtime(hours, legal_holiday=SUN, week_start=SUN)
		self.assertEqual(sum(v[0] for v in res.values()), 13)

	def test_legal_holiday(self):
		res = calc.daily_overtime({D(2027, 5, 9): 5}, legal_holiday=SUN, week_start=SUN)
		self.assertEqual(res[D(2027, 5, 9)], (0, 5))

	def test_flex(self):
		# 31 日の月の総枠は 40 × 31 ÷ 7 ≒ 177.14 時間。平日 19 日に 10 時間ずつ
		hours = {d: 10 for d in lf.workdays("2027-05-03", "2027-05-31")[:19]}
		ot, hol = calc.flex_overtime(hours, 2027, 5, legal_holiday=SUN)
		self.assertAlmostEqual(ot, 190 - 40 * 31 / 7, places=4)

	def status(self, months, cur=(2027, 5), projected=None, year_from=(2027, 4)):
		ym = [m for m in sorted(months) if m >= year_from]
		if cur not in ym:
			ym.append(cur)
		return calc.MonthStatus(current=cur, months=months, year_months=ym, projected=projected)

	def kinds(self, agreement, status):
		return {(f.type, f.level) for f in calc.check(agreement, status)}

	def test_monthly_levels(self):
		a = calc.Agreement()
		self.assertIn((calc.T_MONTHLY, calc.LEVEL_NOTICE), self.kinds(a, self.status({(2027, 5): (36, 0)})))
		self.assertIn((calc.T_MONTHLY, calc.LEVEL_PROJECTED), self.kinds(a, self.status({(2027, 5): (30, 0)}, projected=(50, 0))))
		self.assertIn((calc.T_MONTHLY, calc.LEVEL_EXCEEDED), self.kinds(a, self.status({(2027, 5): (45.5, 0)})))
		self.assertEqual(self.kinds(a, self.status({(2027, 5): (45, 0)}, projected=(45, 0)))
			& {(calc.T_MONTHLY, calc.LEVEL_EXCEEDED), (calc.T_MONTHLY, calc.LEVEL_PROJECTED)}, set())

	def test_total_100_is_strictly_less_than(self):
		a = calc.Agreement(special_clause=True, special_monthly_limit=99, special_annual_limit=720, special_months=6)
		self.assertIn((calc.T_TOTAL_100, calc.LEVEL_EXCEEDED), self.kinds(a, self.status({(2027, 5): (80, 20)})))

	def test_average_80(self):
		a = calc.Agreement(special_clause=True, special_monthly_limit=99, special_annual_limit=720, special_months=6)
		kinds = self.kinds(a, self.status({(2027, 4): (85, 0), (2027, 5): (70, 6)}))
		self.assertIn((calc.T_AVERAGE_80, calc.LEVEL_EXCEEDED), kinds)  # (85 + 76) / 2 = 80.5

	def test_special_months_count(self):
		a = calc.Agreement(special_clause=True, special_monthly_limit=80, special_annual_limit=720, special_months=6)
		months = {(2026, 11 + i) if i < 2 else (2027, i - 1): (50, 0) for i in range(6)}  # 2026-11〜2027-04 に 6 回
		months[(2027, 5)] = (46, 0)
		kinds = self.kinds(a, self.status(months, year_from=(2026, 11)))
		self.assertIn((calc.T_SPECIAL_COUNT, calc.LEVEL_EXCEEDED), kinds)


def add_attendance(employee, d, hours=None, in_time=None, out_time=None, status="Present"):
	emp = frappe.db.get_value("Employee", employee, ["employee_name", "company"], as_dict=True)
	now = now_datetime()
	frappe.db.bulk_insert("Attendance", ["name", "employee", "employee_name", "company", "attendance_date", "status",
		"working_hours", "in_time", "out_time", "docstatus", "creation", "modified", "owner", "modified_by", "naming_series"],
		[(f"JPTEST-ATT-{frappe.generate_hash(length=12)}", employee, emp.employee_name, emp.company, d, status, hours or 0,
			in_time, out_time, 1, now, now, "Administrator", "Administrator", "HR-ATT-.YYYY.-")])


def checkin(employee, at, log_type):
	frappe.get_doc({"doctype": "Employee Checkin", "employee": employee, "time": at, "log_type": log_type}).insert(ignore_permissions=True)


def weekdays(start, end):
	return lf.workdays(start, end)


class TestOvertimeAlerts(JPHRTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		lf.ensure_all()

	def setUp(self):
		# 統合テストのロールバックはクラスの終わりなので、テストごとに協定と警告を消す
		frappe.db.delete("JP Overtime Agreement", {"company": fx.COMPANY})
		frappe.db.delete(alerts.ALERT, {"company": fx.COMPANY})

	def make_agreement(self, **kw):
		values = {"doctype": "JP Overtime Agreement", "company": fx.COMPANY, "valid_from": "2027-04-01", "valid_to": "2028-03-31",
			"monthly_limit": 45, "annual_limit": 360, "legal_holiday": "日曜", "week_start": "日曜", "warning_ratio": 80,
			"interval_hours": 11, "missing_punch_days": 3, "notify_employee": 1, "notify_manager": 1, "notify_hr": 1}
		values.update(kw)
		doc = frappe.get_doc(values).insert()
		doc.submit()
		return doc

	def employee(self, **contract_kw):
		emp = lf.make_employee("2027-04-01", **contract_kw)
		return frappe._dict(name=emp.name, employee_name=emp.employee_name, company=emp.company, date_of_joining=emp.date_of_joining)

	def alerts_of(self, employee):
		return {(a.alert_type, a.level, a.period) for a in frappe.get_all(alerts.ALERT, filters={"employee": employee},
			fields=["alert_type", "level", "period"])}

	def test_agreement_limits(self):
		with self.assertRaises(frappe.ValidationError):
			self.make_agreement(monthly_limit=46)
		with self.assertRaises(frappe.ValidationError):
			self.make_agreement(variable_hours=1, monthly_limit=45, annual_limit=320)
		with self.assertRaises(frappe.ValidationError):
			self.make_agreement(special_clause=1, special_monthly_limit=100, special_annual_limit=720, special_months=6)
		with self.assertRaises(frappe.ValidationError):
			self.make_agreement(special_clause=1, special_monthly_limit=80, special_annual_limit=721, special_months=6)
		with self.assertRaises(frappe.ValidationError):
			self.make_agreement(special_clause=1, special_monthly_limit=80, special_annual_limit=720, special_months=7)
		with self.assertRaises(frappe.ValidationError):
			self.make_agreement(valid_to="2028-04-01")
		self.make_agreement()
		with self.assertRaises(frappe.ValidationError):
			self.make_agreement(valid_from="2027-10-01", valid_to="2028-09-30")

	def test_projection_then_exceeded(self):
		self.make_agreement()
		emp = self.employee()
		for d in weekdays("2027-05-01", "2027-05-31"):
			add_attendance(emp.name, d, hours=11)  # 1 日 3 時間の時間外
		# 5/15 の時点（5/14 まで 10 日で 30 時間）：月末の見込み 63 時間で超過見込み
		alerts.run("2027-05-15", [emp.name])
		self.assertIn(("時間外労働（月）", "超過見込み", "2027-05"), self.alerts_of(emp.name))
		# 同じ段階では重ねて出さない
		self.assertEqual(alerts.run("2027-05-16", [emp.name]), [])
		# 月が明けると実績 63 時間で超過
		alerts.run("2027-06-01", [emp.name])
		self.assertIn(("時間外労働（月）", "超過", "2027-05"), self.alerts_of(emp.name))

	def test_notifications(self):
		self.make_agreement()
		manager = self.employee()
		manager_user = fx.ensure_user("jp-ot-manager@example.com", ["Employee"])
		frappe.db.set_value("Employee", manager.name, "user_id", manager_user)
		emp = lf.make_employee("2027-04-01")
		user = fx.ensure_user("jp-ot-employee@example.com", ["Employee"])
		frappe.db.set_value("Employee", emp.name, {"user_id": user, "reports_to": manager.name})
		for d in weekdays("2027-05-01", "2027-05-31"):
			add_attendance(emp.name, d, hours=10.5)
		created = alerts.run("2027-06-01", [emp.name])
		doc = next(a for a in created if a.alert_type == "時間外労働（月）")
		self.assertEqual(doc.level, "超過")
		notified = set(frappe.db.get_value(alerts.ALERT, doc.name, "notified_to").split(", "))
		self.assertTrue({user, manager_user, lf.HR_USER} <= notified, notified)
		self.assertTrue(frappe.db.exists("Notification Log", {"for_user": user, "document_name": doc.name}))

	def test_holiday_work_and_manager(self):
		self.make_agreement()
		emp = self.employee()
		add_attendance(emp.name, D(2027, 5, 9), hours=8)  # 日曜（法定休日）
		agreement = frappe.get_last_doc("JP Overtime Agreement", filters={"company": fx.COMPANY, "docstatus": 1})
		st = alerts.month_status(emp.name, agreement, "2027-06-01")
		self.assertEqual(st.months[(2027, 5)], (0, 8))
		# 管理監督者は上限の照合をしない
		boss = self.employee(is_manager=1)
		for d in weekdays("2027-05-01", "2027-05-31"):
			add_attendance(boss.name, d, hours=12)
		self.assertFalse({a for a in self.alerts_of(boss.name) if a[0].startswith("時間外")} | {
			a.alert_type for a in alerts.run("2027-06-01", [boss.name]) if a.alert_type.startswith("時間外")})

	def test_missing_punch(self):
		self.make_agreement()
		emp = self.employee()
		# 6/7（月）：出勤だけ、6/8（火）：打刻なし、6/9（水）：出勤・退勤あり、6/10（木）は確かめる日
		checkin(emp.name, datetime(2027, 6, 7, 9), "IN")
		checkin(emp.name, datetime(2027, 6, 9, 9), "IN")
		checkin(emp.name, datetime(2027, 6, 9, 18), "OUT")
		alerts.run("2027-06-10", [emp.name])
		found = {(a[0], a[2]) for a in self.alerts_of(emp.name)}
		self.assertIn(("未打刻", "2027-06-07"), found)
		self.assertIn(("未打刻", "2027-06-08"), found)
		self.assertNotIn(("未打刻", "2027-06-09"), found)

	def test_missing_punch_skips_leave_and_holidays(self):
		self.make_agreement()
		emp = self.employee()
		add_attendance(emp.name, D(2027, 6, 7), status="On Leave")
		for d in (D(2027, 6, 8), D(2027, 6, 9)):
			add_attendance(emp.name, d, hours=8)
		# 6/5・6/6 は土日、6/7 は休暇、6/8・6/9 は勤怠が確定済み
		alerts.run("2027-06-10", [emp.name])
		self.assertFalse({a for a in self.alerts_of(emp.name) if a[0] == "未打刻"})

	def test_interval(self):
		self.make_agreement()
		emp = self.employee()
		checkin(emp.name, datetime(2027, 6, 7, 9), "IN")
		checkin(emp.name, datetime(2027, 6, 7, 23), "OUT")
		checkin(emp.name, datetime(2027, 6, 8, 8), "IN")  # 休息 9 時間
		checkin(emp.name, datetime(2027, 6, 8, 18), "OUT")
		checkin(emp.name, datetime(2027, 6, 9, 9), "IN")  # 休息 15 時間
		checkin(emp.name, datetime(2027, 6, 9, 18), "OUT")
		alerts.run("2027-06-10", [emp.name])
		found = {(a[0], a[2]) for a in self.alerts_of(emp.name)}
		self.assertIn(("勤務間インターバル", "2027-06-08"), found)
		self.assertNotIn(("勤務間インターバル", "2027-06-09"), found)
		# 6/7 の時間外：14 時間 − 休憩 1 時間 − 8 時間 = 5 時間
		agreement = frappe.get_last_doc("JP Overtime Agreement", filters={"company": fx.COMPANY, "docstatus": 1})
		self.assertEqual(alerts.month_hours(emp.name, agreement, 2027, 6, until="2027-06-07"), (5, 0))

	def test_status_report(self):
		self.make_agreement()
		emp = self.employee()
		for d in weekdays("2027-05-01", "2027-05-31"):
			add_attendance(emp.name, d, hours=11)
		_cols, rows = report.execute({"company": fx.COMPANY, "as_of": "2027-06-01", "only_flagged": 1})
		row = next(r for r in rows if r.employee == emp.name)
		self.assertEqual((row.overtime, row.judgement), (63, "超過"))
		self.assertIn("時間外労働（月）", row.findings)
