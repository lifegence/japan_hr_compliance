"""源泉所得税・住民税（JP Withholding）：税額表・電算機計算の特例・賞与・通勤手当の非課税・住民税の特別徴収。"""

from decimal import Decimal
from unittest import TestCase

import frappe

from japan_hr_compliance.jp_withholding import calc
from japan_hr_compliance.jp_withholding import constants as C
from japan_hr_compliance.jp_withholding import resident_tax
from japan_hr_compliance.tests import fixtures as fx
from japan_hr_compliance.tests import si_fixtures as sf
from japan_hr_compliance.tests.test_si_monthly import SITestCase

MEANS_VEHICLE = calc.MEANS_VEHICLE


class TestTaxTables(TestCase):
	def test_denshi_examples(self):
		"""国税庁「月額表の甲欄を適用する給与等に対する税額の電算機計算の特例について」の計算例。"""
		# 令和8年分
		self.assertEqual(calc.denshi_tax(2026, 175000, 2), 210)
		self.assertEqual(calc.denshi_tax(2026, 446000, 8), 940)
		self.assertEqual(calc.denshi_tax(2026, 775200, 3), 59470)
		# 令和9年分以降
		self.assertEqual(calc.denshi_tax(2027, 177000, 2), 110)
		self.assertEqual(calc.denshi_tax(2027, 446000, 8), 770)
		self.assertEqual(calc.denshi_tax(2027, 775200, 3), 58790)

	def test_monthly_table_examples(self):
		"""同じ資料の「月額表甲欄の税額」（7 人を超える 1 人ごとに 1,610 円、74 万円超の加算）。"""
		self.assertEqual(calc.monthly_tax(2026, 175000, 2), 250)
		self.assertEqual(calc.monthly_tax(2026, 446000, 8), 2620 - 1610)
		self.assertEqual(calc.monthly_tax(2026, 775200, 3), 59477)
		self.assertEqual(calc.monthly_tax(2027, 177000, 2), 150)
		self.assertEqual(calc.monthly_tax(2027, 446000, 8), 2450 - 1610)
		self.assertEqual(calc.monthly_tax(2027, 775200, 3), 58787)
		# 甲欄の 0 円の境目（令和8年分 105,000 円未満、令和9年分 111,000 円未満）
		self.assertEqual(calc.monthly_tax(2026, 104999, 0), 0)
		self.assertEqual(calc.monthly_tax(2026, 105000, 0), 170)
		self.assertEqual(calc.monthly_tax(2027, 110999, 0), 0)
		self.assertEqual(calc.monthly_tax(2027, 111000, 0), 140)
		self.assertEqual(calc.monthly_tax(2026, 740000, 0), 71680)
		self.assertEqual(calc.monthly_tax(2026, 3500000, 7), 1080000)

	def test_otsu(self):
		self.assertEqual(calc.monthly_tax(2026, 100000, column=calc.OTSU), 3063)  # 3.063%
		self.assertEqual(calc.monthly_tax(2026, 105000, column=calc.OTSU), 3800)
		self.assertEqual(calc.monthly_tax(2026, 740000, column=calc.OTSU), 259200)
		self.assertEqual(calc.monthly_tax(2026, 1710000, column=calc.OTSU), 655400)
		# 従たる給与の扶養控除等申告書の扶養親族等 1 人ごとに 1,610 円を控除
		self.assertEqual(calc.monthly_tax(2026, 105000, 1, calc.OTSU), 3800 - 1610)
		# 乙欄に電算機計算の特例は使えない（税額表で計算する）
		self.assertEqual(calc.monthly_tax(2026, 105000, 0, calc.OTSU, calc.METHOD_DENSHI), 3800)

	def test_bonus(self):
		self.assertEqual(calc.bonus_rate(2026, 81999, 0), 0)
		self.assertEqual(calc.bonus_rate(2026, 82000, 0), Decimal("2.042"))
		self.assertEqual(calc.bonus_rate(2026, 300000, 2), Decimal("4.084"))
		self.assertEqual(calc.bonus_rate(2026, 3495000, 0), Decimal("45.945"))
		self.assertEqual(calc.bonus_rate(2027, 3717000, 9), Decimal("45.945"))
		self.assertEqual(calc.bonus_rate(2026, 223999, column=calc.OTSU), Decimal("10.21"))
		self.assertEqual(calc.bonus_rate(2026, 295000, column=calc.OTSU), Decimal("30.63"))
		self.assertEqual(calc.bonus_rate(2027, 295000, column=calc.OTSU), Decimal("20.42"))
		result = calc.bonus_tax(2026, 600000, 300000, 2)
		self.assertEqual((result.tax, result.rate), (24504, Decimal("4.084")))
		# 前月の給与がない：月額表で（賞与 ÷ 6）の税額 × 6
		self.assertEqual(calc.bonus_tax(2026, 900000, 0, 0).tax, calc.monthly_tax(2026, 150000, 0) * 6)
		# 賞与が前月の 10 倍を超える
		over = calc.bonus_tax(2026, 2000001, 200000, 1)
		self.assertIsNone(over.rate)
		share = 2000001 // 6
		self.assertEqual(over.tax, (calc.monthly_tax(2026, share + 200000, 1) - calc.monthly_tax(2026, 200000, 1)) * 6)
		# 計算期間が 6 か月を超える
		long = calc.bonus_tax(2026, 900000, 0, 0, period_months=12)
		self.assertEqual(long.tax, calc.monthly_tax(2026, 75000, 0) * 12)

	def test_unsupported_year(self):
		with self.assertRaises(calc.TaxTableNotFound):
			calc.monthly_tax(2025, 300000)

	def test_commute_limits(self):
		self.assertEqual(calc.commute_nontaxable_limit("2026-06-25", calc.MEANS_TRANSIT, fare=180000), 150000)
		self.assertEqual(calc.commute_nontaxable_limit("2026-06-25", MEANS_VEHICLE, 1.9), 0)
		self.assertEqual(calc.commute_nontaxable_limit("2026-03-25", MEANS_VEHICLE, 12, parking_fee=8000), 7300)
		# 令和8年4月以後：駐車場等の料金（5,000 円まで）を加算、95km 以上の区分
		self.assertEqual(calc.commute_nontaxable_limit("2026-04-25", MEANS_VEHICLE, 12, parking_fee=8000), 12300)
		self.assertEqual(calc.commute_nontaxable_limit("2026-04-25", MEANS_VEHICLE, 100), 66400)
		self.assertEqual(calc.commute_nontaxable_limit("2026-03-25", MEANS_VEHICLE, 100), 38700)
		self.assertEqual(calc.commute_nontaxable_limit("2026-04-25", calc.MEANS_BOTH, 3, 148000, 3000), 150000)
		self.assertEqual(calc.commute_nontaxable_limit("2026-04-25", calc.MEANS_BOTH, 3, 10000, 3000), 10000 + 4200 + 3000)


def settings(**values):
	frappe.db.delete("JP Payroll Settings", {"company": fx.COMPANY})
	return frappe.get_doc({"doctype": "JP Payroll Settings", "company": fx.COMPANY, **values}).insert()


def set_employee(employee, **values):
	doc = frappe.get_doc("Employee", employee)
	for key, value in values.items():
		doc.set(key, value)
	doc.save(ignore_permissions=True)
	return doc


def deduction(slip, kind):
	name = frappe.db.get_value("Salary Component", {"jp_withholding_kind": kind}, "name")
	return sum(r.amount for r in slip.deductions if r.salary_component == name)


def si_total(slip):
	kinds = frappe.get_all("Salary Component", filters={"jp_si_component_kind": ("is", "set")}, pluck="name")
	return sum(r.amount for r in slip.deductions if r.salary_component in kinds)


class TestSlipWithholding(SITestCase):
	def setUp(self):
		super().setUp()
		frappe.local.jp_withholding_component_cache = None
		frappe.db.set_value("Salary Component", sf.COMMUTE, "jp_tax_class", C.COMMUTE)
		frappe.db.set_value("Salary Component", sf.BONUS, "jp_tax_class", C.TAXABLE)
		frappe.db.delete("JP Resident Tax", {"company": fx.COMPANY})
		self.settings = settings()

	def test_monthly_kou_dependents_and_commute(self):
		emp = sf.make_employee(joining="2026-04-01")
		set_employee(emp.name, jp_commute_means=MEANS_VEHICLE, jp_commute_distance=12, jp_commute_parking=8000,
			jp_tax_self_widow="ひとり親",
			jp_dependents=[{"dependent_name": "試験 一郎", "relation": "子", "birth_date": "2008-05-01"},
				{"dependent_name": "試験 二郎", "relation": "子", "birth_date": "2016-05-01", "disability_class": "一般障害者"},
				{"dependent_name": "試験 花", "relation": "母", "birth_date": "1950-01-01"}],
			jp_dependent_incomes=[{"dependent_name": "試験 一郎", "tax_year": 2026, "estimated_income": 0, "tax_class": "控除対象扶養親族"},
				{"dependent_name": "試験 二郎", "tax_year": 2026, "estimated_income": 0, "tax_class": "16歳未満の扶養親族"},
				{"dependent_name": "試験 花", "tax_year": 2026, "estimated_income": 1500000, "tax_class": "対象外"}])
		slip = sf.make_slip(emp.name, "2026-06-01", additional=[(sf.COMMUTE, 20000)])
		self.assertEqual(slip.jp_commute_nontaxable, 12300)  # 10km 以上 15km 未満 7,300 円＋駐車場 5,000 円
		self.assertEqual(slip.jp_taxable_pay, 300000 + 20000 - 12300)
		self.assertEqual(slip.jp_tax_si_amount, si_total(slip))
		self.assertGreater(slip.jp_tax_si_amount, 0)
		# 控除対象扶養親族 1＋障害者の扶養親族 1＋ひとり親 1
		self.assertEqual(slip.jp_tax_dependents, 3)
		base = 300000 + 20000 - 12300 - si_total(slip)
		self.assertEqual(slip.jp_tax_base, base)
		self.assertEqual(deduction(slip, C.INCOME_TAX), calc.monthly_tax(2026, base, 3))
		self.assertIn("月額表 甲欄", slip.jp_tax_detail)
		self.assertEqual(slip.net_pay, slip.gross_pay - slip.total_deduction)

	def test_otsu_and_denshi(self):
		emp = sf.make_employee(joining="2026-04-01")
		set_employee(emp.name, jp_tax_column=calc.OTSU)
		slip = sf.make_slip(emp.name, "2026-06-01")
		self.assertEqual(deduction(slip, C.INCOME_TAX), calc.monthly_tax(2026, slip.jp_tax_base, 0, calc.OTSU))
		set_employee(emp.name, jp_tax_column=calc.KOU)
		self.settings.withholding_method = calc.METHOD_DENSHI
		self.settings.save()
		slip.save()
		self.assertEqual(deduction(slip, C.INCOME_TAX), calc.denshi_tax(2026, slip.jp_tax_base, 0))
		# 計算しない設定では行を外す
		self.settings.withholding = 0
		self.settings.save()
		slip.save()
		self.assertEqual(deduction(slip, C.INCOME_TAX), 0)

	def test_bonus(self):
		emp = sf.make_employee(joining="2026-04-01")
		may = sf.make_slip(emp.name, "2026-05-01", submit=True)
		bonus = sf.make_slip(emp.name, "2026-06-30", posting_date="2026-06-30", start_date="2026-06-30", end_date="2026-06-30",
			payroll_frequency="", salary_structure=sf.STRUCTURE, jp_is_bonus=1, additional=[(sf.BONUS, 600000)])
		# 給与構造の基本給（300,000 円）と賞与が同じ明細にある：基本給は月額表、賞与は算出率の表
		self.assertEqual(bonus.jp_taxable_pay, 900000)
		self.assertEqual(may.jp_tax_base, 300000 - si_total(may))
		bonus_si = sum(l.employee_amount for l in bonus.jp_si_lines if l.category == "賞与")
		monthly_si = sum(l.employee_amount for l in bonus.jp_si_lines if l.category == "月額")
		ei = si_total(bonus) - bonus_si - monthly_si
		bonus_si += round(ei * 600000 / 900000)
		self.assertEqual(bonus.jp_bonus_tax_base, 600000 - bonus_si)
		self.assertEqual(bonus.jp_tax_base, 300000 - (si_total(bonus) - bonus_si))
		rate = calc.bonus_rate(2026, may.jp_tax_base, 0)
		expected = int(Decimal(str(bonus.jp_bonus_tax_base)) * rate / 100) + calc.monthly_tax(2026, bonus.jp_tax_base, 0)
		self.assertEqual(deduction(bonus, C.INCOME_TAX), expected)
		self.assertIn("算出率の表", bonus.jp_tax_detail)
		self.assertEqual(deduction(bonus, C.RESIDENT_TAX), 0)

	def test_resident_tax(self):
		emp = sf.make_employee(joining="2026-04-01")
		rt = frappe.get_doc({"doctype": "JP Resident Tax", "employee": emp.name, "fiscal_year": 2026, "annual_amount": 120100,
			"first_month_amount": 10100, "monthly_amount": 10000, "municipality": "架空市"}).insert()
		self.assertEqual(len(rt.months), 12)
		self.assertEqual(rt.months[0].month, "2026-06")
		may = sf.make_slip(emp.name, "2026-05-01")
		self.assertEqual(deduction(may, C.RESIDENT_TAX), 0)  # 前年度の通知がない
		june = sf.make_slip(emp.name, "2026-06-01", submit=True)
		self.assertEqual(deduction(june, C.RESIDENT_TAX), 10100)
		self.assertEqual(frappe.db.get_value("JP Resident Tax Month", {"parent": rt.name, "month": "2026-06"}, "collected"), 1)
		june.cancel()
		self.assertEqual(frappe.db.get_value("JP Resident Tax Month", {"parent": rt.name, "month": "2026-06"}, "collected"), 0)
		# 退職時の一括徴収：9 月に退職 → 9 月〜翌年 5 月の 9 か月分
		frappe.db.set_value("Employee", emp.name, {"relieving_date": "2026-09-30", "jp_resident_tax_on_leave": resident_tax.LUMP_SUM})
		sept = sf.make_slip(emp.name, "2026-09-01")
		self.assertEqual(deduction(sept, C.RESIDENT_TAX), 90000)
		self.assertIn("一括徴収", sept.jp_tax_detail)

	def test_import_notices(self):
		a = sf.make_employee(joining="2026-04-01")
		b = sf.make_employee(joining="2026-04-01")
		content = ("従業員,市区町村コード,市区町村,年税額,6月分,7月分,8月分\n"
			f"{a.name},999999,架空市,\"120,100\",\"10,100\",\"10,000\",\n"
			f"{b.name},999998,架空町,60000,5500,5500,4500\n")
		result = resident_tax.import_notices(2026, content=content)
		self.assertEqual(len(result["created"]), 2)
		doc_b = frappe.get_doc("JP Resident Tax", {"employee": b.name, "fiscal_year": 2026})
		self.assertEqual([r.amount for r in doc_b.months][:4], [5500, 5500, 4500, 5500])
		# 変更通知の取込：徴収済みの月は残す
		frappe.db.set_value("JP Resident Tax Month", {"parent": doc_b.name, "month": "2026-06"}, "collected", 1)
		content = f"従業員,年税額,6月分,7月分\n{b.name},50000,4000,4000\n"
		result = resident_tax.import_notices(2026, content=content)
		self.assertEqual(result["updated"], [doc_b.name])
		doc_b.reload()
		self.assertEqual((doc_b.months[0].amount, doc_b.months[1].amount), (5500, 4000))
		with self.assertRaises(frappe.ValidationError):
			resident_tax.import_notices(2026, content="従業員,年税額\nX,1\n")
