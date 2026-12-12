"""給与計算（JP Payroll）：割増賃金・欠勤控除、給与明細の交付、給与の振込データ。"""

from decimal import ROUND_HALF_UP, Decimal
from unittest import skipUnless
from unittest.mock import patch

import frappe

from japan_hr_compliance.jp_hr_core import consent
from japan_hr_compliance.jp_payroll import constants as C
from japan_hr_compliance.jp_payroll import delivery
from japan_hr_compliance.tests import fixtures as fx
from japan_hr_compliance.tests import si_fixtures as sf
from japan_hr_compliance.tests.test_si_monthly import SITestCase

SUMMARY = "JP Attendance Summary"
MONTHLY_HOURS = 40 * 52 / 12  # 雇用契約（週 40 時間、年間所定労働日数なし）から


def yen(v):
	return float(Decimal(str(v)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def has_banking():
	return "japan_banking" in frappe.get_installed_apps()


def closed_summary(employee, month, **hours):
	"""確定済みの月次集計（勤怠からの集計を通さず、時間だけを入れる）。"""
	doc = frappe.get_doc({"doctype": SUMMARY, "employee": employee, "company": fx.COMPANY, "month": month, "docstatus": 1,
		"overtime_hours": 0, "over60_hours": 0, "night_hours": 0, "legal_holiday_hours": 0, "nonlegal_holiday_hours": 0,
		"within_legal_hours": 0, "absent_days": 0, **hours})
	doc.set_new_name()
	doc.db_insert()
	return doc


def row(slip, kind, parentfield="earnings"):
	name = frappe.db.get_value("Salary Component", {"jp_payroll_kind": kind}, "name")
	return sum(r.amount for r in slip.get(parentfield) if r.salary_component == name)


class TestPremiumPay(SITestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Salary Component", sf.BASIC, "jp_premium_base", 1)
		frappe.local.jp_payroll_kind_cache = None
		frappe.db.delete("JP Payroll Settings", {"company": fx.COMPANY})
		frappe.db.delete(SUMMARY, {"company": fx.COMPANY})
		self.settings = frappe.get_doc({"doctype": "JP Payroll Settings", "company": fx.COMPANY}).insert()

	def hourly(self, base=300000):
		return base / MONTHLY_HOURS

	def test_premium_lines(self):
		emp = sf.make_employee(joining="2026-04-01")
		closed_summary(emp.name, "2026-06-01", overtime_hours=30, night_hours=2, legal_holiday_hours=8)
		slip = sf.make_slip(emp.name, "2026-06-01")
		h = self.hourly()
		self.assertEqual(row(slip, C.OVERTIME), yen(h * 1.25 * 30))
		self.assertEqual(row(slip, C.NIGHT), yen(h * 0.25 * 2))
		self.assertEqual(row(slip, C.HOLIDAY), yen(h * 1.35 * 8))
		self.assertEqual(row(slip, C.OVER60), 0)
		self.assertEqual(slip.gross_pay, 300000 + yen(h * 1.25 * 30) + yen(h * 0.25 * 2) + yen(h * 1.35 * 8))
		self.assertAlmostEqual(slip.jp_monthly_hours, round(MONTHLY_HOURS, 2))
		self.assertIn("時間外手当：30.0 時間", slip.jp_premium_detail)
		html = frappe.get_print("Salary Slip", slip.name, print_format=C.PRINT_FORMAT, doc=slip)
		for text in ("給与明細書", "時間外手当", "割増賃金の計算", "差引支給額"):
			self.assertIn(text, html)

	def test_over_60_hours(self):
		emp = sf.make_employee(joining="2026-04-01")
		closed_summary(emp.name, "2026-06-01", overtime_hours=70, over60_hours=10)
		slip = sf.make_slip(emp.name, "2026-06-01")
		self.assertEqual(row(slip, C.OVERTIME), yen(self.hourly() * 1.25 * 60))
		self.assertEqual(row(slip, C.OVER60), yen(self.hourly() * 1.5 * 10))

	def test_within_legal_and_rounding(self):
		self.settings.update({"hours_rounding": "30分未満切捨て・30分以上切上げ"})
		self.settings.save()
		emp = sf.make_employee(joining="2026-04-01")
		closed_summary(emp.name, "2026-06-01", overtime_hours=10.4, within_legal_hours=3.5)
		slip = sf.make_slip(emp.name, "2026-06-01")
		self.assertEqual(row(slip, C.OVERTIME), yen(self.hourly() * 1.25 * 10))
		self.assertEqual(row(slip, C.WITHIN_LEGAL), yen(self.hourly() * 1.0 * 4))

	def test_manager_gets_only_night_premium(self):
		emp = sf.make_employee(joining="2026-04-01", contract={"is_manager": 1})
		closed_summary(emp.name, "2026-06-01", overtime_hours=30, night_hours=4, legal_holiday_hours=8)
		slip = sf.make_slip(emp.name, "2026-06-01")
		self.assertEqual((row(slip, C.OVERTIME), row(slip, C.HOLIDAY)), (0, 0))
		self.assertEqual(row(slip, C.NIGHT), yen(self.hourly() * 0.25 * 4))

	def test_absence_deduction(self):
		self.settings.update({"absence_deduction": 1})
		self.settings.save()
		emp = sf.make_employee(joining="2026-04-01")
		closed_summary(emp.name, "2026-06-01", absent_days=2)
		slip = sf.make_slip(emp.name, "2026-06-01")
		self.assertEqual(row(slip, C.ABSENCE, "deductions"), yen(300000 / 21 * 2))

	def test_fixed_monthly_hours_and_no_settings(self):
		self.settings.update({"monthly_hours_basis": "固定値", "fixed_monthly_hours": 160})
		self.settings.save()
		emp = sf.make_employee(joining="2026-04-01")
		closed_summary(emp.name, "2026-06-01", overtime_hours=10)
		slip = sf.make_slip(emp.name, "2026-06-01")
		self.assertEqual(row(slip, C.OVERTIME), yen(300000 / 160 * 1.25 * 10))
		# 設定のない会社では行を作らない
		frappe.db.delete("JP Payroll Settings", {"company": fx.COMPANY})
		frappe.clear_document_cache("JP Payroll Settings", fx.COMPANY)
		slip.save()
		self.assertEqual(row(slip, C.OVERTIME), 0)

	def test_rates_below_statutory_minimum(self):
		self.settings.rate_overtime = 20
		with self.assertRaises(frappe.ValidationError):
			self.settings.save()


class TestPayslipDelivery(SITestCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete("JP Payroll Settings", {"company": fx.COMPANY})
		# hrms の「確定時に給与明細をメールで送る」は使わない（交付は deliver_payslips で行う）
		frappe.db.set_single_value("Payroll Settings", "email_salary_slip_to_employee", 0)

	def test_email_only_with_consent(self):
		agreed = sf.make_employee(joining="2026-04-01")
		user = fx.ensure_user("jp-payslip-agreed@example.com", ["Employee"])
		frappe.db.set_value("Employee", agreed.name, {"user_id": user, "prefered_email": user})
		consent.record_consent(agreed.name, consent.PAYSLIP, consent_datetime="2026-05-01 09:00:00")
		paper = sf.make_employee(joining="2026-04-01")
		slips = [sf.make_slip(e.name, "2026-06-01", submit=True).name for e in (agreed, paper)]
		with patch.object(frappe, "attach_print", return_value={"fname": "slip.pdf", "fcontent": b"%PDF-1.4"}) as attach, \
				patch.object(frappe, "sendmail") as sendmail:
			result = delivery.deliver_payslips(slips=slips)
			self.assertEqual((result["email"], result["paper"]), ([agreed.name], [paper.name]))
			self.assertEqual(frappe.db.get_value("Salary Slip", slips[0], "jp_delivery"), C.DELIVERY_EMAIL)
			self.assertEqual(frappe.db.get_value("Salary Slip", slips[1], "jp_delivery"), C.DELIVERY_PAPER)
			sendmail.assert_called_once()
			self.assertEqual(sendmail.call_args.kwargs["recipients"], [user])
			self.assertEqual(sendmail.call_args.kwargs["reference_name"], slips[0])
			self.assertEqual(attach.call_args.kwargs["print_format"], C.PRINT_FORMAT)
			# 交付済みは送り直さない
			self.assertEqual(delivery.deliver_payslips(slips=slips)["skipped"], [agreed.name, paper.name])


@skipUnless(has_banking(), "japan_banking がインストールされていない")
class TestSalaryTransfer(SITestCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete("JP Payroll Settings", {"company": fx.COMPANY})
		if not frappe.db.exists("Bank", "テスト給与銀行"):
			frappe.get_doc({"doctype": "Bank", "bank_name": "テスト給与銀行", "jp_bank_code": "0009", "jp_bank_kana": "ﾃｽﾄｷﾕｳﾖ"}).insert()
		account = frappe.db.get_value("Account", {"company": fx.COMPANY, "account_type": "Bank", "is_group": 0}, "name")
		own = frappe.db.get_value("Bank Account", {"company": fx.COMPANY, "is_company_account": 1}, "name")
		if not own:
			own = frappe.get_doc({"doctype": "Bank Account", "account_name": "給与口座", "bank": "テスト給与銀行", "company": fx.COMPANY,
				"is_company_account": 1, "account": account, "jp_branch_code": "001", "jp_branch_kana": "ﾎﾝﾃﾝ", "jp_account_type": "普通",
				"jp_account_number": "1111111", "jp_holder_kana": "ﾃｽﾄｼﾞﾝｼﾞ(ｶ", "jp_requester_code": "1234567890"}).insert().name
		frappe.get_doc({"doctype": "JP Payroll Settings", "company": fx.COMPANY, "bank_account": own}).insert()

	def employee_with_account(self, fixed=None):
		emp = sf.make_employee(joining="2026-04-01")
		doc = frappe.get_doc("Employee", emp.name)
		doc.append("jp_bank_accounts", {"priority": 1, "bank_code": "0005", "bank_name": "ミツイ", "branch_code": "123",
			"branch_name": "シブヤ", "account_type": "普通", "account_no": "7654321", "holder_kana": "シケン タロウ", "fixed_amount": fixed})
		if fixed:
			doc.append("jp_bank_accounts", {"priority": 2, "bank_code": "0001", "bank_name": "ミズホ", "branch_code": "456",
				"branch_name": "シンジユク", "account_type": "普通", "account_no": "1234567", "holder_kana": "シケン タロウ"})
		doc.save(ignore_permissions=True)
		consent.record_consent(emp.name, consent.BANK_TRANSFER, consent_datetime="2026-05-01 09:00:00")
		return emp

	def test_transfer_file(self):
		split = self.employee_with_account(fixed=30000)
		cash = sf.make_employee(joining="2026-04-01")
		slips = [frappe.get_doc("Salary Slip", sf.make_slip(e.name, "2026-06-01", submit=True).name) for e in (split, cash)]
		result = delivery.build_transfer(fx.COMPANY, slips, "2026-06-25")
		self.assertEqual(result["cash"], [cash.name])
		self.assertEqual(result["count"], 2)
		net = int(slips[0].rounded_total or slips[0].net_pay)
		self.assertEqual(result["total"], net)
		records = result["content"].decode("cp932").split("\r\n")
		self.assertEqual(records[0][:2], "11")  # 給与振込
		self.assertEqual([r[80:90] for r in records if r.startswith("2")], [f"{30000:010d}", f"{net - 30000:010d}"])
		self.assertTrue(all(len(r.encode("cp932")) == 120 for r in records if r))
