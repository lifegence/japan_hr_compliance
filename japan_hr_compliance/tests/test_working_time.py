"""労働時間の月次集計と締め（JP Attendance Summary）。"""

from datetime import date, datetime, timedelta

import frappe
from frappe.tests import UnitTestCase

from japan_hr_compliance.jp_attendance import calc, summary
from japan_hr_compliance.tests import fixtures as fx
from japan_hr_compliance.tests import leave_fixtures as lf
from japan_hr_compliance.tests.base import JPHRTestCase
from japan_hr_compliance.tests.test_overtime import add_attendance, checkin

D = date
MON, SUN = 0, 6


class TestWorkingTimeCalc(UnitTestCase):
	def feb(self, worked_override=None):
		"""2027-02（28 日、月曜始まり）。第 1 週は平日 10 時間、第 2 週は平日 6 時間、第 3・4 週は平日 8 時間の変形。"""
		days = {}
		for i in range(28):
			d = D(2027, 2, 1) + timedelta(days=i)
			week, wd = divmod(i, 7)
			scheduled = 0 if wd >= 5 else (10, 6, 8, 8)[week]
			days[d] = [scheduled, scheduled, wd == 6]
		for d, h in (worked_override or {}).items():
			days[d][0] = h
		return {d: tuple(v) for d, v in days.items()}

	def total(self, days):
		day_ot, week_ot, period_ot = calc.variable_overtime(days, D(2027, 2, 1), D(2027, 2, 28), week_start=MON)
		return sum(day_ot.values()), sum(week_ot.values()), period_ot

	def test_variable_as_scheduled(self):
		self.assertEqual(self.total(self.feb()), (0, 0, 0))

	def test_variable_three_steps(self):
		# 第 1 週の月曜 11 時間（所定 10 → 1 時間）、第 2 週の月曜 9 時間（所定 6 → 8 を超えた 1 時間）。
		# 第 2 週の 6→8 の 2 時間は日・週では法定内だが、期間の総枠（160 時間）を超える
		days = self.feb({D(2027, 2, 1): 11, D(2027, 2, 8): 9})
		self.assertEqual(self.total(days), (2, 0, 2))

	def test_variable_week_over_scheduled(self):
		# 第 2 週（所定 30 時間）の平日を 8 時間ずつ働くと週 40 時間で週の超過はなく、期間の総枠を 10 時間超える
		days = self.feb({D(2027, 2, 8) + timedelta(days=i): 8 for i in range(5)})
		self.assertEqual(self.total(days), (0, 0, 10))
		# 第 1 週（所定 50 時間）の土曜に 5 時間：週の所定 50 時間を超えた 5 時間
		days = self.feb({D(2027, 2, 6): 5})
		self.assertEqual(self.total(days), (0, 5, 0))

	def test_flex_three_months(self):
		# 4〜6 月（91 日、総枠 520 時間）。4 月は週平均 50 時間（214.29 時間）を超えた分、最終月に総枠の残り
		ot = calc.flex_period_overtime([(2027, 4, 230), (2027, 5, 160), (2027, 6, 160)], 3)
		self.assertAlmostEqual(ot[(2027, 4)], 230 - 50 * 30 / 7, places=6)
		self.assertEqual(ot[(2027, 5)], 0)
		self.assertAlmostEqual(sum(ot.values()), 550 - 520, places=6)
		# 期間の途中（4〜5 月）では最終月の精算をしない
		ot = calc.flex_period_overtime([(2027, 4, 230), (2027, 5, 160)], 3)
		self.assertAlmostEqual(sum(ot.values()), 230 - 50 * 30 / 7, places=6)

	def test_night(self):
		self.assertEqual(calc.night_hours(datetime(2027, 5, 10, 21), datetime(2027, 5, 11, 6)), 7)
		self.assertEqual(calc.night_hours(datetime(2027, 5, 10, 20), datetime(2027, 5, 10, 23, 30)), 1.5)
		self.assertEqual(calc.night_hours(datetime(2027, 5, 10, 9), datetime(2027, 5, 10, 18)), 0)
		self.assertEqual(calc.night_hours(datetime(2027, 5, 10, 4), datetime(2027, 5, 10, 9)), 1)


class TestAttendanceSummary(JPHRTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		lf.ensure_all()

	def setUp(self):
		frappe.db.delete("JP Overtime Agreement", {"company": fx.COMPANY})
		frappe.db.delete(summary.SUMMARY, {"company": fx.COMPANY})
		frappe.flags.jp_leave_today = "2027-06-01"

	def tearDown(self):
		frappe.flags.jp_leave_today = None
		super().tearDown()

	def make(self, employee, month="2027-05-01"):
		return frappe.get_doc({"doctype": summary.SUMMARY, "employee": employee, "company": fx.COMPANY, "month": month}).insert()

	def test_normal_month(self):
		emp = lf.make_employee("2027-04-01")
		for d in lf.workdays("2027-05-01", "2027-05-31"):
			add_attendance(emp.name, d, hours=9, in_time=datetime.combine(d, datetime.min.time()) + timedelta(hours=9),
				out_time=datetime.combine(d, datetime.min.time()) + timedelta(hours=19))
		add_attendance(emp.name, D(2027, 5, 9), hours=5)  # 日曜（法定休日）
		add_attendance(emp.name, D(2027, 5, 15), hours=4)  # 土曜（所定休日）：週 40 時間を超える
		doc = self.make(emp.name)
		self.assertEqual(doc.scheduled_days, 21)
		self.assertEqual(doc.overtime_hours, 21 + 4)
		self.assertEqual((doc.legal_holiday_hours, doc.nonlegal_holiday_hours), (5, 4))
		self.assertEqual(doc.within_legal_hours, 0)
		self.assertEqual(doc.total_hours, 21 * 9 + 4 + 5)
		self.assertEqual(doc.over60_hours, 0)

	def test_within_legal_and_night(self):
		# 所定 6 時間のパートが 7 時間：1 時間は法定内残業。1 日だけ 20 時〜23 時 30 分の勤務
		emp = lf.make_employee("2027-04-01", daily_hours_h=6, weekly_hours_h=30)
		for d in lf.workdays("2027-05-03", "2027-05-07"):
			add_attendance(emp.name, d, hours=7)
		add_attendance(emp.name, D(2027, 5, 10), hours=3.5, in_time=datetime(2027, 5, 10, 20), out_time=datetime(2027, 5, 10, 23, 30))
		doc = self.make(emp.name)
		self.assertEqual((doc.overtime_hours, doc.within_legal_hours), (0, 5))
		self.assertEqual(doc.night_hours, 1.5)

	def test_shift_and_monthly_variable(self):
		shift = "JPテスト変形10時間"
		if not frappe.db.exists("Shift Type", shift):
			frappe.get_doc({"doctype": "Shift Type", "name": shift, "start_time": "08:00:00", "end_time": "19:00:00",
				"jp_break_minutes": 60}).insert(ignore_permissions=True)
		emp = lf.make_employee("2027-04-01", working_time_system=summary.MONTHLY_VARIABLE)
		sa = frappe.get_doc({"doctype": "Shift Assignment", "employee": emp.name, "shift_type": shift, "company": fx.COMPANY,
			"start_date": "2027-05-03", "end_date": "2027-05-07", "status": "Active"}).insert(ignore_permissions=True)
		sa.submit()
		# 5/3〜7 は所定 10 時間のシフトで 10 時間、他の平日は所定 8 時間で 8 時間：日・週の超過はない
		for d in lf.workdays("2027-05-01", "2027-05-31"):
			add_attendance(emp.name, d, hours=10 if d <= D(2027, 5, 7) else 8)
		doc = self.make(emp.name)
		self.assertEqual(doc.working_time_system, summary.MONTHLY_VARIABLE)
		self.assertEqual(next(r for r in doc.days if str(r.date) == "2027-05-03").scheduled, 10)
		# 月の総枠 40 × 31 ÷ 7 ≒ 177.14 時間に対し、総労働時間 50 + 16 × 8 = 178 時間
		self.assertAlmostEqual(doc.overtime_hours, round(178 - 40 * 31 / 7, 2), places=2)

	def test_flex_contract_period(self):
		with self.assertRaises(frappe.ValidationError):
			lf.make_employee("2027-04-01", working_time_system=summary.FLEX, working_period_start="2027-04-01", working_period_months=4)
		emp = lf.make_employee("2027-04-01", working_time_system=summary.FLEX, working_period_start="2027-04-01", working_period_months=1)
		for d in lf.workdays("2027-05-01", "2027-05-31"):
			add_attendance(emp.name, d, hours=9)
		doc = self.make(emp.name)
		self.assertAlmostEqual(doc.overtime_hours, round(21 * 9 - 40 * 31 / 7, 2), places=2)

	def test_close_locks_attendance(self):
		emp = lf.make_employee("2027-04-01")
		for d in lf.workdays("2027-05-01", "2027-05-31"):
			add_attendance(emp.name, d, hours=8)
		doc = self.make(emp.name)
		doc.submit()
		att = frappe.get_doc("Attendance", {"employee": emp.name, "attendance_date": "2027-05-10"})
		with self.assertRaises(frappe.ValidationError):
			att.cancel()
		with self.assertRaises(frappe.ValidationError):
			checkin(emp.name, datetime(2027, 5, 12, 9), "IN")
		# 翌月は変更できる
		checkin(emp.name, datetime(2027, 6, 1, 9), "IN")
		# 同じ月の集計は 2 つ作れない
		with self.assertRaises(frappe.ValidationError):
			self.make(emp.name)
		doc.cancel()
		checkin(emp.name, datetime(2027, 5, 12, 9), "OUT")

	def test_missing_punch_blocks_close(self):
		emp = lf.make_employee("2027-04-01")
		for d in lf.workdays("2027-05-01", "2027-05-28"):
			add_attendance(emp.name, d, hours=8)
		# 5/31（月）は打刻も勤怠もない
		doc = self.make(emp.name)
		self.assertEqual(doc.missing_punch_days, 1)
		with self.assertRaises(frappe.ValidationError):
			doc.submit()
		doc.reload()
		doc.missing_punch_confirmed = 1
		doc.save()
		doc.submit()
		self.assertEqual(doc.docstatus, 1)

	def test_salary_slip_hours(self):
		emp = lf.make_employee("2027-04-01")
		for d in lf.workdays("2027-05-01", "2027-05-31"):
			add_attendance(emp.name, d, hours=10)
		doc = self.make(emp.name)
		doc.submit()
		slip = frappe.new_doc("Salary Slip")
		slip.update({"employee": emp.name, "start_date": "2027-05-01", "end_date": "2027-05-31"})
		summary.set_salary_slip_hours(slip)
		self.assertEqual((slip.jp_attendance_summary, slip.jp_overtime_hours), (doc.name, 42))
		# 締めていない月は 0
		slip.update({"start_date": "2027-06-01", "end_date": "2027-06-30"})
		summary.set_salary_slip_hours(slip)
		self.assertEqual((slip.jp_attendance_summary, slip.jp_overtime_hours), (None, 0))

	def test_make_summaries(self):
		emp = lf.make_employee("2027-04-01")
		created = summary.make_summaries(fx.COMPANY, "2027-05-15", [emp.name])
		self.assertEqual(created, 1)
		self.assertEqual(summary.make_summaries(fx.COMPANY, "2027-05-15", [emp.name]), 0)
