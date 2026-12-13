"""証明書・通知書のテスト（在籍証明書・退職証明書・雇用契約期間満了通知書・異動通知書・辞令）。"""

from unittest.mock import patch

import frappe
from frappe.utils import add_days, add_years, getdate, today

from japan_hr_compliance.jp_hr_core import certificate as cert
from japan_hr_compliance.jp_hr_core import consent
from japan_hr_compliance.jp_hr_core.doctype.jp_hr_certificate import jp_hr_certificate as api
from japan_hr_compliance.tests import fixtures as fx
from japan_hr_compliance.tests.base import JPHRTestCase
from japan_hr_compliance.tests.test_personnel_order import ensure_department, ensure_designation, order

DOCTYPE = "JP HR Certificate"


def certificate(employee, certificate_type, **kw):
	return frappe.get_doc({"doctype": DOCTYPE, "employee": employee, "certificate_type": certificate_type, **kw}).insert(
		ignore_permissions=True
	)


class TestHRCertificate(JPHRTestCase):
	def test_enrollment(self):
		"""在籍証明書：社員の情報から入社日・所属を差し込み、交付すると PDF を残す。退職後は作れない。"""
		dept = ensure_department("テスト総務部")
		emp = fx.make_employee(joining="2024-04-01", department=dept, designation=ensure_designation("テスト主任"))
		frappe.db.set_single_value("JP HR Settings", "certificate_issuer", "代表取締役 架空太郎")
		doc = certificate(emp.name, cert.ENROLLMENT, purpose="賃貸住宅の契約のため", show_position=1)
		self.assertEqual(str(doc.date_of_joining), "2024-04-01")
		self.assertEqual(doc.department_text, "テスト総務部")
		self.assertEqual(doc.issuer, "代表取締役 架空太郎")
		html = frappe.render_template("japan_hr_compliance/templates/jp_hr_certificate.html", {"doc": doc})
		for text in ("在籍証明書", "2024年04月01日", "テスト総務部", "テスト主任", "賃貸住宅の契約のため"):
			self.assertIn(text, html)
		doc.submit()
		self.assertEqual(frappe.get_doc("File", {"file_url": doc.pdf}).get_content()[:4], b"%PDF")
		with self.assertRaises(frappe.ValidationError):
			doc.delete()  # 交付した記録は消せない

		left = fx.make_employee(joining="2020-04-01", relieving_date=add_days(today(), -10), status="Left",
			jp_separation_type="自己都合")
		with self.assertRaises(frappe.ValidationError):
			certificate(left.name, cert.ENROLLMENT)

	def test_retirement_shows_only_what_was_requested(self):
		"""退職証明書：本人が請求した事項だけを載せる（労基法22条3項）。選んだ事項の内容は必須。"""
		emp = fx.make_employee(joining="2021-04-01", relieving_date="2026-03-31", reason_for_leaving="自己都合による退職",
			jp_separation_type="自己都合")
		with self.assertRaises(frappe.ValidationError):
			certificate(emp.name, cert.RETIREMENT)  # 何も選んでいない
		with self.assertRaises(frappe.ValidationError):
			certificate(emp.name, cert.RETIREMENT, show_wage=1).submit()  # 賃金の内容がないまま交付はできない
		doc = certificate(emp.name, cert.RETIREMENT, show_period=1, show_reason=1)
		self.assertEqual(doc.period_text, "2021年04月01日から2026年03月31日まで")
		html = frappe.render_template("japan_hr_compliance/templates/jp_hr_certificate.html", {"doc": doc})
		self.assertIn("自己都合による退職", html)
		self.assertIn("使用期間", html)
		for label in ("賃金", "業務の種類", "その事業における地位"):
			self.assertNotIn(label, html)

	def test_non_renewal_notice(self):
		"""雇用契約期間満了通知書：3回以上更新した契約は30日前までの予告が要る。遅いと警告を残す。"""
		emp = fx.make_employee(joining="2023-04-01")
		fixed = {"fixed_term": 1, "employment_class": "契約社員", "expected_period": "2か月を超える見込み", "renewal": "更新する場合がある",
			"renewal_criteria": "業務量"}
		for i, year in enumerate((2023, 2024, 2025, 2026)):
			contract = fx.make_contract(emp.name, f"{year}-04-01", contract_start=f"{year}-04-01", contract_end=f"{year + 1}-03-31",
				**fixed, **({"change_reason": "更新"} if i else {}))
		doc = certificate(emp.name, cert.NON_RENEWAL, contract=contract.name, issue_date="2027-03-15",
			non_renewal_reason="担当業務の終了のため")
		self.assertTrue(doc.advance_notice_required)
		self.assertIn("30 日前", doc.notice_warning)
		doc.issue_date = "2027-02-01"
		doc.save()
		self.assertFalse(doc.notice_warning)
		html = frappe.render_template("japan_hr_compliance/templates/jp_hr_certificate.html", {"doc": doc})
		self.assertIn("2027年03月31日をもって期間満了", html)
		self.assertIn("担当業務の終了のため", html)

		other = fx.make_employee()
		with self.assertRaises(frappe.ValidationError):
			certificate(other.name, cert.NON_RENEWAL, contract=contract.name)  # ほかの人の契約

	def test_order_to_appointment_and_transfer_notice(self):
		"""辞令・異動通知書：発令から文面を作る。"""
		sales, dev = ensure_department("テスト営業部"), ensure_department("テスト開発部")
		emp = fx.make_employee(department=sales)
		o = order(emp.name, "異動", today(), new_department=dev, new_designation=ensure_designation("テスト課長"))
		appointment = frappe.get_doc(DOCTYPE, api.make_from_order(o.name))
		self.assertEqual(appointment.certificate_type, cert.APPOINTMENT)
		self.assertEqual(appointment.order_text, "テスト開発部勤務を命ずる\nテスト課長に任ずる")
		notice = frappe.get_doc(DOCTYPE, api.make_from_order(o.name, cert.TRANSFER))
		self.assertIn("所属：テスト営業部 → テスト開発部", notice.change_text)
		html = frappe.render_template("japan_hr_compliance/templates/jp_hr_certificate.html", {"doc": appointment})
		self.assertIn("テスト開発部勤務を命ずる", html)
		self.assertNotIn("殿", html)  # 辞令は宛名ではなく氏名を書く

	def test_electronic_delivery_needs_the_request(self):
		"""書面以外の交付は、本人の電子交付の希望の記録がいる。"""
		emp = fx.make_employee()
		doc = certificate(emp.name, cert.ENROLLMENT, method="従業員ポータル")
		with self.assertRaises(frappe.ValidationError):
			doc.submit()
		consent.record_consent(emp.name, consent.CERTIFICATE, consent.AGREE, method="Web")
		doc.reload()
		doc.save()
		self.assertTrue(doc.electronic_request)
		doc.submit()

	def test_portal_request(self):
		"""ポータル：在職中は在籍証明書、退職後 2 年までは退職証明書を請求できる。"""
		user = fx.ensure_user(f"cert-{frappe.generate_hash(length=6)}@example.com", ["Employee"])
		emp = fx.make_employee(user_id=user)
		frappe.set_user(user)
		try:
			name = api.request_certificate(cert.ENROLLMENT, purpose="ローンの申込み")
			with self.assertRaises(frappe.ValidationError):
				api.request_certificate(cert.RETIREMENT, items='["show_period"]')  # 退職日が決まっていない
			with self.assertRaises(frappe.ValidationError):
				api.request_certificate(cert.TRANSFER)
		finally:
			frappe.set_user("Administrator")
		doc = frappe.get_doc(DOCTYPE, name)
		self.assertTrue(doc.requested_by_employee)
		self.assertEqual(doc.employee, emp.name)

		frappe.db.set_value("Employee", emp.name, {"relieving_date": add_days(today(), -30), "status": "Left"})
		frappe.set_user(user)
		try:
			name = api.request_certificate(cert.RETIREMENT, items='["show_period", "show_job", "show_unknown"]')
			with self.assertRaises(frappe.ValidationError):
				api.request_certificate(cert.ENROLLMENT)
		finally:
			frappe.set_user("Administrator")
		doc = frappe.get_doc(DOCTYPE, name)
		self.assertEqual((doc.show_period, doc.show_job, doc.show_wage), (1, 1, 0))

		with patch.object(cert, "today", return_value=add_days(add_years(getdate(add_days(today(), -30)), 2), 1)):
			self.assertFalse(cert.can_claim_retirement(emp.name))  # 退職から 2 年を過ぎた
