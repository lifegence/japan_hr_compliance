"""年末調整（JP Year End Adjustment）：年税額の計算、給与明細での精算、源泉徴収票・法定調書の作成用データ。"""

from datetime import date
from unittest import TestCase

import frappe

from japan_hr_compliance.jp_withholding import calc, nencho
from japan_hr_compliance.jp_withholding import constants as C
from japan_hr_compliance.jp_withholding.report.jp_statutory_report_data import jp_statutory_report_data as report
from japan_hr_compliance.tests import fixtures as fx
from japan_hr_compliance.tests import si_fixtures as sf
from japan_hr_compliance.tests.test_si_monthly import SITestCase
from japan_hr_compliance.tests.test_withholding import deduction, set_employee, settings

YEA = "JP Year End Adjustment"


class TestNencho(TestCase):
	def test_nta_example(self):
		"""国税庁「令和8年分 年末調整のしかた」の設例（57・58 ページ）。"""
		family = [
			nencho.Family("配偶者", "配偶者", date(1985, 3, 1), 500000),
			nencho.Family("一般", "子", date(2009, 5, 1)),
			nencho.Family("特定", "子", date(2005, 5, 1)),
			nencho.Family("老人", "父", date(1950, 1, 1), cohabiting=True, disability="一般障害者", elderly_parent_cohabiting=True),
			nencho.Family("特定親族", "子", date(2006, 8, 1), 1000000),
		]
		r = nencho.compute(2026, salary=8970000, withheld=156670, social_insurance=1386102, family=family,
			life=dict(new_general=80000, old_general=35000, care_medical=80000, new_pension=30000, old_pension=90000),
			earthquake=42000, old_long_term=14800, housing_loan=76500)
		expected = dict(salary_income=7020000, income_adjustment=47000, salary_income_adjusted=6973000, life_insurance=120000,
			earthquake=50000, spouse=380000, specified_relative=410000, dependents_total=1860000, basic=620000,
			total_deductions=4826102, taxable=2146000, computed_tax=117100, housing_loan=76500, annual_income_tax=40600,
			annual_tax=41400, difference=-115270)
		self.assertEqual({k: getattr(r, k) for k in expected}, expected)

	def test_salary_income_table(self):
		self.assertEqual(nencho.salary_income(2026, 740999), 0)
		self.assertEqual(nencho.salary_income(2026, 741000), 1000)
		self.assertEqual(nencho.salary_income(2026, 2190999), 1450999)
		self.assertEqual(nencho.salary_income(2026, 2191000), 1451000)
		self.assertEqual(nencho.salary_income(2026, 2384000), 1588800)
		self.assertEqual(nencho.salary_income(2026, 6599999), 4836800)
		self.assertEqual(nencho.salary_income(2026, 7654321), 5788888)  # 36 ページの例
		self.assertEqual(nencho.income_adjustment(2026, 8765432), 26544)  # 同
		self.assertEqual(nencho.income_adjustment(2026, 12000000), 150000)
		with self.assertRaises(calc.TaxTableNotFound):
			nencho.salary_income(2026, 20000000)
		with self.assertRaises(calc.TaxTableNotFound):
			nencho.salary_income(2025, 3000000)

	def test_deductions(self):
		# 基礎控除（令和8年分：合計所得金額 489 万円以下 104 万円）
		self.assertEqual(nencho.basic_deduction(2026, 4890000), 1040000)
		self.assertEqual(nencho.basic_deduction(2026, 4890001), 670000)
		self.assertEqual(nencho.basic_deduction(2026, 25000001), 0)
		# 配偶者控除・配偶者特別控除
		self.assertEqual(nencho.spouse_deduction(2026, 9000000, 620000, 50), (380000, "配偶者控除"))
		self.assertEqual(nencho.spouse_deduction(2026, 9000000, 620000, 70), (480000, "配偶者控除"))
		self.assertEqual(nencho.spouse_deduction(2026, 9500000, 1000000, 50), (240000, "配偶者特別控除"))
		self.assertEqual(nencho.spouse_deduction(2026, 9600000, 1330000, 50), (10000, "配偶者特別控除"))
		self.assertEqual(nencho.spouse_deduction(2026, 9000000, 1330001, 50), (0, ""))
		self.assertEqual(nencho.spouse_deduction(2026, 10000001, 0, 50), (0, ""))
		# 特定親族特別控除
		self.assertEqual(nencho.specified_relative_deduction(2026, 620000), 0)
		self.assertEqual(nencho.specified_relative_deduction(2026, 850000), 630000)
		self.assertEqual(nencho.specified_relative_deduction(2026, 1230000), 30000)
		self.assertEqual(nencho.specified_relative_deduction(2026, 1230001), 0)
		# 生命保険料控除（23 歳未満の扶養親族がいる場合の一般の生命保険料）
		self.assertEqual(nencho.life_insurance(2026, new_general=100000, care_medical=50000, new_pension=100000), 112500)
		self.assertEqual(nencho.life_insurance(2026, new_general=100000, has_under23=True), 55000)
		self.assertEqual(nencho.life_insurance(2026, old_general=120000), 50000)
		self.assertEqual(nencho.earthquake_insurance(2026, 30000, 30000), 45000)
		# 本人の区分と障害者・16 歳未満
		items, spouse, specified = nencho.family_deductions(2026, [nencho.Family("子", "子", date(2015, 1, 1), disability="特別障害者")],
			self_widow="ひとり親", working_student=True, own_income=3000000)
		self.assertEqual([(i.kind, i.amount) for i in items], [("特別障害者", 400000), ("ひとり親", 350000), ("勤労学生", 270000)])


class TestYearEndAdjustment(SITestCase):
	def setUp(self):
		super().setUp()
		frappe.local.jp_withholding_component_cache = None
		frappe.db.delete(YEA, {"company": fx.COMPANY})
		frappe.db.delete("JP Resident Tax", {"company": fx.COMPANY})
		settings()
		self.emp = sf.make_employee(joining="2026-10-01")
		set_employee(self.emp.name,
			jp_dependents=[{"dependent_name": "試験 花子", "relation": "配偶者", "birth_date": "1990-04-01"},
				{"dependent_name": "試験 一郎", "relation": "子", "birth_date": "2016-06-01"}],
			jp_dependent_incomes=[{"dependent_name": "試験 花子", "tax_year": 2026, "estimated_income": 0, "tax_class": "源泉控除対象配偶者"},
				{"dependent_name": "試験 一郎", "tax_year": 2026, "estimated_income": 0, "tax_class": "16歳未満の扶養親族"}])
		self.slips = [sf.make_slip(self.emp.name, m, submit=True) for m in ("2026-10-01", "2026-11-01")]
		self.december = sf.make_slip(self.emp.name, "2026-12-01")

	def make(self, **values):
		return frappe.get_doc({"doctype": YEA, "employee": self.emp.name, "year": 2026, "target_slip": self.december.name,
			**values}).insert()

	def test_refund_and_statement(self):
		doc = self.make(life_new_general=60000)
		slips = self.slips + [self.december]
		self.assertEqual(doc.slip_count, 3)
		self.assertEqual(doc.pay_total, 900000)
		withheld = sum(deduction(s, C.INCOME_TAX) for s in slips)
		self.assertEqual(doc.withheld_total, withheld)
		self.assertEqual(doc.si_from_pay, sum(s.jp_tax_si_amount for s in slips))
		self.assertEqual([r.dependent_name for r in doc.family], ["試験 花子", "試験 一郎"])
		self.assertEqual(doc.family[0].deduction_kind, "配偶者控除")
		self.assertEqual(doc.spouse_deduction, 380000)
		# 23 歳未満の扶養親族（16 歳未満の子を含む）がいるので、計算式Ⅱ：60,000 円 × 1/2 ＋ 15,000 円
		self.assertEqual(doc.life_deduction, 45000)
		# 給与 90 万円：給与所得 16 万円に対し所得控除が上回るので年税額 0、徴収した税額の全額を還付
		self.assertEqual(doc.salary_income, 900000 - 740000)
		self.assertEqual((doc.annual_tax, doc.difference), (0, -withheld))
		self.assertGreater(withheld, 0)
		doc.submit()
		self.assertEqual(doc.status, "精算待ち")
		self.december.reload()
		refund = sum(r.amount for r in self.december.earnings if r.salary_component == C.YEAR_END_REFUND)
		self.assertEqual(refund, withheld)
		self.assertEqual(self.december.jp_taxable_pay, 300000)  # 還付は非課税
		self.december.submit()
		self.assertEqual(frappe.db.get_value(YEA, doc.name, "status"), "精算済み")
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(YEA, doc.name).cancel()
		# 源泉徴収票の記載事項と帳票
		s = frappe.get_attr("japan_hr_compliance.jp_withholding.year_end.statement")(doc.name)
		self.assertEqual((s.pay_total, s.withheld, s.spouse, s.under16), (900000, 0, "有", 1))
		self.assertEqual(s.joined, frappe.utils.getdate("2026-10-01"))
		html = frappe.get_print(YEA, doc.name, print_format="JP Withholding Statement")
		for text in ("令和8年分", "給与所得の源泉徴収票", "900,000", "試験 一郎"):
			self.assertIn(text, html)
		# 法定調書の作成用データ：年末調整済み・役員以外で 500 万円以下は税務署に提出しない
		_cols, rows = report.execute({"year": 2026, "company": fx.COMPANY})
		row = next(r for r in rows if r["employee"] == self.emp.name)
		self.assertEqual((row["adjusted"], row["tax_office"]), ("済", "不要"))

	def test_collection_with_prior_employer(self):
		doc = self.make(prior_pay=6000000, prior_si=900000, prior_tax=50000, prior_company="架空商事株式会社")
		self.assertEqual(doc.pay_total, 6900000)
		self.assertGreater(doc.difference, 0)
		doc.submit()
		self.december.reload()
		self.assertEqual(sum(r.amount for r in self.december.deductions if r.salary_component == C.YEAR_END_COLLECT),
			doc.difference)
		# 年末調整の後に明細の支給が変わったら確定できない
		abbr = frappe.db.get_value("Salary Component", sf.OVERTIME, "salary_component_abbr")
		self.december.append("earnings", {"salary_component": sf.OVERTIME, "abbr": abbr, "amount": 50000, "default_amount": 50000})
		self.december.save()
		with self.assertRaises(frappe.ValidationError):
			self.december.submit()
		# 年末調整を取り消すと精算の行は外れる
		frappe.get_doc(YEA, doc.name).cancel()
		self.december.reload()
		self.assertFalse([r for r in self.december.deductions if r.salary_component == C.YEAR_END_COLLECT])

	def test_no_adjustment(self):
		doc = self.make(no_adjustment=1, target_slip=None)
		self.assertEqual(doc.pay_total, 600000)  # 確定した 2 か月分
		self.assertEqual(doc.annual_tax, 0)
		doc.submit()
		s = frappe.get_attr("japan_hr_compliance.jp_withholding.year_end.statement")(doc.name)
		self.assertFalse(s.adjusted)
		self.assertEqual(s.withheld, doc.withheld_total)
		self.assertEqual(report.tax_office_required(frappe._dict(pay_total=2600000, adjusted=False, left="2026-11-30"), 0, False)[0],
			True)
		self.assertEqual(report.tax_office_required(frappe._dict(pay_total=1600000, adjusted=True, left=None), 1, False)[0], True)
