"""残業の事前申請のテスト（申請・承認・差戻し・却下と、申請と実績の照合）。"""

import frappe
from frappe.utils import add_days, getdate, today

from japan_hr_compliance.jp_attendance import overtime_request as ot
from japan_hr_compliance.jp_attendance.doctype.jp_overtime_request import jp_overtime_request as api
from japan_hr_compliance.tests import fixtures as fx
from japan_hr_compliance.tests.base import JPHRTestCase

DOCTYPE = "JP Overtime Request"


def last_weekday():
	d = getdate(add_days(today(), -1))
	while d.weekday() >= 5:
		d = add_days(d, -1)
	return getdate(d)


class TestOvertimeRequest(JPHRTestCase):
	def setUp(self):
		super().setUp()
		tag = frappe.generate_hash(length=6)
		self.boss_user = fx.ensure_user(f"ot-boss-{tag}@example.com", ["Employee"])
		self.staff_user = fx.ensure_user(f"ot-staff-{tag}@example.com", ["Employee"])
		self.boss = fx.make_employee(user_id=self.boss_user)
		self.staff = fx.make_employee(user_id=self.staff_user, reports_to=self.boss.name)
		fx.make_contract(self.staff.name, "2025-04-01")

	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()

	def request(self, **kw):
		values = {"doctype": DOCTYPE, "employee": self.staff.name, "work_date": add_days(today(), 1), "planned_start": "18:00:00",
			"planned_end": "20:30:00", "break_minutes": 0, "reason": "月末の締め作業（架空）", **kw}
		return frappe.get_doc(values).insert()

	def test_apply_and_approve(self):
		"""本人が申請し、上長が承認すると確定する。本人は自分の申請を判断できない。"""
		frappe.set_user(self.staff_user)
		doc = self.request()
		self.assertEqual(doc.approver, self.boss_user)
		self.assertEqual(doc.planned_hours, 2.5)
		api.apply(doc.name)
		with self.assertRaises(frappe.PermissionError):
			api.decide(doc.name, ot.APPROVED)
		doc.reload()
		doc.planned_end = "23:00:00"
		with self.assertRaises(frappe.ValidationError):
			doc.save()  # 申請中は変えられない

		frappe.set_user(self.boss_user)
		self.assertTrue(frappe.has_permission(DOCTYPE, "read", doc.name))  # 承認者は共有で開ける
		api.decide(doc.name, ot.APPROVED)
		frappe.set_user("Administrator")
		doc.reload()
		self.assertEqual((doc.docstatus, doc.status, doc.decided_by), (1, ot.APPROVED, self.boss_user))

	def test_return_and_reject_need_a_reason(self):
		frappe.set_user(self.staff_user)
		doc = self.request(planned_start="22:00:00", planned_end="01:00:00", break_minutes=30)
		self.assertEqual(doc.planned_hours, 2.5)  # 日をまたぐ
		api.apply(doc.name)
		frappe.set_user(self.boss_user)
		with self.assertRaises(frappe.ValidationError):
			api.decide(doc.name, ot.RETURNED)
		api.decide(doc.name, ot.RETURNED, comment="翌日の午前に回してください")
		frappe.set_user(self.staff_user)
		doc.reload()
		self.assertEqual((doc.docstatus, doc.status), (0, ot.RETURNED))
		doc.planned_start, doc.planned_end, doc.break_minutes = "18:00:00", "19:00:00", 0
		doc.save()
		api.apply(doc.name)
		frappe.set_user(self.boss_user)
		api.decide(doc.name, ot.REJECTED, comment="今週は残業を止めています")
		frappe.set_user("Administrator")
		doc.reload()
		self.assertEqual((doc.docstatus, doc.status), (1, ot.REJECTED))

	def test_only_own_requests(self):
		other = fx.make_employee()
		frappe.set_user(self.staff_user)
		with self.assertRaises(frappe.PermissionError):
			self.request(employee=other.name)

	def test_warning_without_agreement(self):
		frappe.set_user(self.staff_user)
		doc = self.request()
		if not doc.agreement:
			self.assertIn("36 協定", doc.warning)

	def test_compare_with_actual(self):
		"""承認した時間と実績（所定外）の差を判定する。"""
		self.assertIsNone(ot.judge(0, 0))
		self.assertEqual(ot.judge(0, 1.0), ot.NO_REQUEST)
		self.assertEqual(ot.judge(0, 1.0, has_pending=True), ot.NOT_APPROVED)
		self.assertEqual(ot.judge(2.0, 2.2), ot.OK)  # 許容 15 分以内
		self.assertEqual(ot.judge(2.0, 2.5), ot.OVER)
		self.assertEqual(ot.judge(2.0, 0.5), ot.OK)  # 予定より早く終わった

		d = last_weekday()
		frappe.get_doc({"doctype": "Attendance", "employee": self.staff.name, "attendance_date": d, "status": "Present",
			"working_hours": 10.5, "company": fx.COMPANY}).insert(ignore_permissions=True).submit()
		self.assertEqual(ot.actual_extra(self.staff.name, d), 2.5)  # 所定 8 時間
		self.assertEqual(ot.compare(self.staff.name, d)[3], ot.NO_REQUEST)
		sent = ot.check_day(d, [self.staff.name])
		self.assertEqual([r.result for r in sent], [ot.NO_REQUEST])

		doc = self.request(work_date=d, planned_start="17:00:00", planned_end="19:00:00")
		api.apply(doc.name)
		self.assertEqual(ot.compare(self.staff.name, d)[3], ot.NOT_APPROVED)
		frappe.set_user(self.boss_user)
		api.decide(doc.name, ot.APPROVED)
		frappe.set_user("Administrator")
		self.assertEqual(ot.compare(self.staff.name, d), (2.0, 2.5, 0.5, ot.OVER))

		from japan_hr_compliance.jp_attendance.report.jp_overtime_request_status.jp_overtime_request_status import execute

		_cols, rows = execute({"company": fx.COMPANY, "from_date": d, "to_date": d, "employee": self.staff.name, "only_issues": 1})
		self.assertEqual([(r["approved"], r["actual"], r["result"]) for r in rows], [(2.0, 2.5, ot.OVER)])
