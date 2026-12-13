"""賃金テーブル・給与改定の試算・退職金（#12）。"""

import frappe
from frappe.tests import IntegrationTestCase

from japan_hr_compliance.jp_payroll import retirement
from japan_hr_compliance.jp_payroll.setup import after_migrate
from japan_hr_compliance.tests import fixtures as fx
from japan_hr_compliance.tests import si_fixtures as sf

G1, G2 = "テスト1等級", "テスト2等級"


def grade(name):
	if not frappe.db.exists("Employee Grade", name):
		frappe.get_doc({"doctype": "Employee Grade", "__newname": name}).insert(ignore_permissions=True)
	return name


def ssa(employee, from_date, base=None, grade_=None, table=None, step=None):
	doc = frappe.get_doc({"doctype": "Salary Structure Assignment", "employee": employee, "salary_structure": sf.STRUCTURE,
		"company": fx.COMPANY, "from_date": from_date, "base": base or 0, "currency": "JPY", "jp_grade": grade_,
		"jp_wage_table": table, "jp_wage_step": step,
		"payroll_payable_account": frappe.db.get_value("Company", fx.COMPANY, "default_payroll_payable_account")})
	doc.insert(ignore_permissions=True)
	doc.submit()
	return doc


class TestWageRetirement(IntegrationTestCase):
	def setUp(self):
		sf.ensure_all()
		after_migrate()
		grade(G1), grade(G2)
		t = frappe.get_doc({"doctype": "JP Wage Table", "title": "テスト賃金表", "company": fx.COMPANY, "valid_from": "2020-04-01",
			"gen_grade": G1, "gen_start": 200000, "gen_steps": 20, "gen_pitch": 1500})
		t.make_steps()
		t.update({"gen_grade": G2, "gen_start": 250000, "gen_steps": 20, "gen_pitch": 2000})
		t.make_steps()
		t.insert(ignore_permissions=True)
		self.table = t.name

	def tearDown(self):
		frappe.db.rollback()

	def test_wage_table(self):
		self.assertEqual(len(frappe.get_doc("JP Wage Table", self.table).steps), 40)
		emp = fx.make_employee(joining="2025-04-01")
		a = ssa(emp.name, "2025-04-01", grade_=G1, table=self.table, step=5)
		self.assertEqual(a.base, 206000)  # 200,000 + 1,500 × 4
		with self.assertRaises(frappe.ValidationError):
			ssa(emp.name, "2025-10-01", grade_=G1, table=self.table, step=21)
		t = frappe.get_doc("JP Wage Table", self.table)
		t.append("steps", {"grade": G1, "step": 3, "amount": 1})
		self.assertRaises(frappe.ValidationError, t.save)  # 号俸の重なり

	def test_revision(self):
		a, b = fx.make_employee(joining="2024-04-01"), fx.make_employee(joining="2024-04-01")
		ssa(a.name, "2024-04-01", grade_=G1, table=self.table, step=5)   # 206,000
		ssa(b.name, "2024-04-01", base=300000)                            # 賃金テーブルなし
		rev = frappe.get_doc({"doctype": "JP Salary Revision", "company": fx.COMPANY, "title": "テスト定期昇給", "effective_date": "2026-04-01",
			"wage_table": self.table, "step_increase": 4, "bonus_months": 4, "welfare_rate": 15})
		rev.get_employees()
		rows = {r.employee: r for r in rev.employees}
		self.assertEqual((rows[a.name].step_new, rows[a.name].base_new), (9, 212000))
		rows[b.name].base_new = 306000  # テーブル外の人は手で入れる
		rows[a.name].grade_new, rows[a.name].step_new = G2, 1  # 昇格：2 等級 1 号俸 250,000
		rev.insert(ignore_permissions=True)
		rows = {r.employee: r for r in rev.employees}
		self.assertEqual((rows[a.name].base_new, rows[a.name].increase), (250000, 44000))
		self.assertEqual(rev.monthly_increase, 50000)
		self.assertEqual(rev.annual_cost, round(50000 * 16 * 1.15))
		rev.submit()
		new = frappe.get_doc("Salary Structure Assignment", {"employee": a.name, "from_date": "2026-04-01", "docstatus": 1})
		self.assertEqual((new.jp_grade, new.jp_wage_step, new.base), (G2, 1, 250000))
		self.assertEqual(frappe.db.get_value("Salary Structure Assignment", {"employee": b.name, "from_date": "2026-04-01", "docstatus": 1}, "base"),
			306000)
		rev.cancel()
		self.assertEqual(frappe.db.get_value("Salary Structure Assignment", new.name, "docstatus"), 2)

	def rule(self, method, **kw):
		values = {"doctype": "JP Retirement Allowance Rule", "title": f"テスト退職金{method}", "company": fx.COMPANY, "method": method,
			"min_years": 3, "round_up_month": 1, "point_price": 10000,
			"point_rates": [{"grade": G1, "points_per_year": 10}, {"grade": G2, "points_per_year": 20}],
			"service_rates": [{"years": 3, "rate": 1.5}, {"years": 5, "rate": 3}, {"years": 10, "rate": 8}],
			"reason_rates": [{"reason": "自己都合", "years": 3, "percent": 50}, {"reason": "自己都合", "years": 10, "percent": 80}]}
		values.update(kw)
		return frappe.get_doc(values).insert(ignore_permissions=True).name

	def allowance(self, emp, rule, date, reason):
		return frappe.get_doc({"doctype": "JP Retirement Allowance", "employee": emp, "rule": rule, "retirement_date": date,
			"reason": reason}).insert(ignore_permissions=True)

	def test_service_length(self):
		self.assertEqual(retirement.service_length("2020-04-01", "2026-03-31", True), (6, 0, 72))
		self.assertEqual(retirement.service_length("2020-04-01", "2026-04-10", True), (6, 1, 73))   # 端数 10 日 → 1 か月
		self.assertEqual(retirement.service_length("2020-04-01", "2026-04-10", False), (6, 0, 72))

	def test_points(self):
		emp = fx.make_employee(joining="2018-04-01")
		ssa(emp.name, "2018-04-01", grade_=G1, table=self.table, step=1)
		ssa(emp.name, "2023-04-01", grade_=G2, table=self.table, step=1)
		rule = self.rule("ポイント制")
		# 1 等級 5 年 × 10 + 2 等級 3 年 × 20 = 110 ポイント
		d = self.allowance(emp.name, rule, "2026-03-31", "会社都合")
		self.assertEqual((d.service_years, d.points, d.gross_amount, d.amount), (8, 110, 1100000, 1100000))
		d = self.allowance(emp.name, rule, "2026-03-31", "自己都合")
		self.assertEqual((d.reason_percent, d.amount), (50, 550000))
		self.assertIn("等級 テスト2等級", d.detail)

	def test_service_method_and_minimum(self):
		emp = fx.make_employee(joining="2014-04-01")
		ssa(emp.name, "2014-04-01", base=300000)
		ssa(emp.name, "2025-04-01", base=320000)
		rule = self.rule("勤続年数制")
		d = self.allowance(emp.name, rule, "2026-03-31", "自己都合")  # 12 年：8 か月分 × 80%
		self.assertEqual((d.service_years, d.base_at_retirement, d.service_rate, d.amount), (12, 320000, 8, 2048000))
		short = fx.make_employee(joining="2024-04-01")
		ssa(short.name, "2024-04-01", base=250000)
		self.assertEqual(self.allowance(short.name, rule, "2026-03-31", "会社都合").amount, 0)  # 最低 3 年に満たない
