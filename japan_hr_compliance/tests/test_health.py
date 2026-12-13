"""健康診断・ストレスチェックの管理（#11）。"""

import frappe
from frappe.tests import IntegrationTestCase

from japan_hr_compliance.jp_health import common
from japan_hr_compliance.jp_health.report.jp_health_checkup_report.jp_health_checkup_report import (
	compute as checkup_report,
)
from japan_hr_compliance.jp_health.report.jp_stress_check_report.jp_stress_check_report import (
	compute as stress_report,
)
from japan_hr_compliance.jp_health.setup import after_migrate
from japan_hr_compliance.tests.fixtures import (
	COMPANY,
	ensure_all,
	ensure_workplace,
	make_contract,
	make_employee,
)


def make_user(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0,
			"roles": [{"role": r} for r in roles]}).insert(ignore_permissions=True)
	return email


def done(emp, date, **kw):
	return frappe.get_doc({"doctype": "JP Health Checkup", "employee": emp, "checkup_type": kw.pop("checkup_type", "定期健康診断"),
		"status": "受診済み", "checkup_date": date, **kw}).insert(ignore_permissions=True)


class TestHealth(IntegrationTestCase):
	def setUp(self):
		ensure_all()
		after_migrate()
		if not frappe.db.exists("JP Standard Worker Condition", {"company": COMPANY, "workplace": ("is", "not set"), "valid_from": "2020-01-01"}):
			frappe.get_doc({"doctype": "JP Standard Worker Condition", "company": COMPANY, "valid_from": "2020-01-01",
				"weekly_hours": 40, "monthly_days": 21}).insert(ignore_permissions=True)
		self.on = "2026-11-01"
		# 他のテストのデータと混ざらないよう、テストごとに別の事業場にする
		self.wp = WORKPLACE_HQ = f"テスト健診事業場{frappe.generate_hash(length=5)}"
		ensure_workplace(WORKPLACE_HQ)
		self.full = make_employee(joining="2024-04-01")
		make_contract(self.full.name, "2024-04-01", workplace=WORKPLACE_HQ)
		self.part = make_employee(joining="2024-04-01")  # 週 20 時間：対象外
		make_contract(self.part.name, "2024-04-01", employment_class="パートタイマー", weekly_hours_h=20, daily_hours_h=4, workplace=WORKPLACE_HQ)
		self.new = make_employee(joining="2026-10-20")  # 健診の記録なし：雇入時
		make_contract(self.new.name, "2026-10-20", workplace=WORKPLACE_HQ)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def targets(self, **kw):
		return {t.employee: t for t in common.checkup_targets(COMPANY, self.on, self.wp, **kw)}

	def test_targets_and_due(self):
		done(self.full.name, "2025-11-20")
		t = self.targets()
		self.assertNotIn(self.part.name, t)
		self.assertEqual(str(t[self.full.name].due_date), "2026-11-20")
		self.assertEqual(t[self.full.name].state, "期限が近い")
		self.assertEqual((t[self.new.name].next_type, t[self.new.name].state), ("雇入時の健康診断", "期限超過"))
		done(self.full.name, "2026-05-01", checkup_type="特定業務従事者の健康診断")  # 6 か月ごと
		self.assertEqual(str(self.targets()[self.full.name].due_date), "2026-11-01")
		done(self.new.name, "2026-10-25", checkup_type="雇入時の健康診断")
		self.assertNotIn(self.new.name, self.targets(only_due=True))

	def test_reminders(self):
		frappe.db.set_value("Employee", self.new.name, "user_id", make_user("hc-new@example.com", ["Employee"]))
		done(self.full.name, "2026-03-01")
		self.assertEqual(common.send_checkup_reminders(COMPANY, self.on, self.wp), {"notified": 1, "no_user": 0})
		planned = frappe.get_all("JP Health Checkup", filters={"employee": self.new.name, "status": "予定"}, fields=["name", "reminder_count"])
		self.assertEqual([p.reminder_count for p in planned], [1])
		self.assertTrue(frappe.db.exists("Notification Log", {"for_user": "hc-new@example.com", "document_name": planned[0].name}))
		common.send_checkup_reminders(COMPANY, self.on, self.wp)  # 2 回目は同じ記録に数える
		self.assertEqual(frappe.db.get_value("JP Health Checkup", planned[0].name, "reminder_count"), 2)

	def test_findings_and_report(self):
		a = done(self.full.name, "2026-06-10", blood_pressure_finding=1, judgment="要精密検査", ecg_done=0)
		self.assertEqual(a.any_finding, 1)
		done(self.new.name, "2026-10-25", judgment="異常なし")
		with self.assertRaises(frappe.ValidationError):
			done(self.part.name, "2026-06-10", ecg_done=0, ecg_finding=1)
		d = checkup_report(COMPANY, self.wp, "2026-04-01", "2027-03-31", "定期健康診断")
		self.assertEqual((d.examined, d.with_findings, d.doctor_instructed), (2, 1, 1))
		items = {x.item: x for x in d["items"]}
		self.assertEqual((items["血圧"].done, items["血圧"].findings), (2, 1))
		self.assertEqual(items["心電図検査"].done, 1)
		self.assertGreaterEqual(d.enrolled, 3)

	def test_permissions(self):
		officer = make_user("hc-officer@example.com", ["JP Health Officer"])
		hr = make_user("hc-hr@example.com", ["JP HR User", "HR Manager"])
		me = make_user("hc-me@example.com", [])
		frappe.db.set_value("Employee", self.full.name, "user_id", me)
		frappe.get_doc("User", me).add_roles("Employee")  # hrms は従業員に紐づかないユーザーから Employee ロールを外す
		mine, other = done(self.full.name, "2026-06-10"), done(self.new.name, "2026-10-25")
		frappe.set_user(me)
		self.assertEqual({r.name for r in frappe.get_list("JP Health Checkup")}, {mine.name})
		self.assertTrue(frappe.has_permission("JP Health Checkup", "read", mine.name))
		self.assertFalse(frappe.has_permission("JP Health Checkup", "read", other.name))
		self.assertFalse(frappe.has_permission("JP Health Checkup", "write", mine.name))
		frappe.set_user(hr)  # 人事担当でも結果は見られない
		self.assertFalse(frappe.has_permission("JP Health Checkup", "read", other.name))
		frappe.set_user(officer)
		self.assertTrue(frappe.has_permission("JP Health Checkup", "write", other.name))
		self.assertTrue(frappe.has_permission("Employee", "select"))  # 従業員を選べるが、従業員の情報は見られない
		self.assertFalse(frappe.has_permission("Employee", "read"))
		self.assertTrue(frappe.has_permission("JP Workplace", "read"))

	def test_stress_check(self):
		implementer = make_user("hc-impl@example.com", ["JP Stress Check Implementer"])
		officer = make_user("hc-officer@example.com", ["JP Health Officer"])
		r = common.start_stress_check(COMPANY, 2026, self.wp, self.on)
		self.assertEqual(r["created"], 2)  # 短時間の人は対象外
		self.assertEqual(common.start_stress_check(COMPANY, 2026, self.wp, self.on)["created"], 0)
		name = frappe.db.get_value("JP Stress Check", {"employee": self.full.name, "fiscal_year": 2026})
		doc = frappe.get_doc("JP Stress Check", name)
		doc.update({"status": "受検済み", "taken_on": "2026-11-05", "high_stress": 1, "interview_on": "2026-11-20"})
		self.assertRaises(frappe.ValidationError, doc.save)  # 申出のない面接指導
		doc = frappe.get_doc("JP Stress Check", name)
		doc.update({"status": "受検済み", "taken_on": "2026-11-05", "high_stress": 1, "interview_on": "2026-11-20"})
		doc.interview_requested_on = "2026-11-10"
		doc.save()
		d = stress_report(COMPANY, self.wp, 2026)
		self.assertEqual((d.invited, d.taken, d.interviewed), (2, 1, 1))
		# 個人の結果（高ストレス）は実施者だけ。健康管理担当には見えない
		frappe.set_user(officer)
		self.assertIsNone(frappe.get_list("JP Stress Check", filters={"name": name}, fields=["high_stress"])[0].get("high_stress"))
		frappe.set_user(implementer)
		self.assertEqual(frappe.get_list("JP Stress Check", filters={"name": name}, fields=["high_stress"])[0].high_stress, 1)
