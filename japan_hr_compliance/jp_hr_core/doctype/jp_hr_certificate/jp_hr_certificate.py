"""証明書・通知書（JP HR Certificate）。確定（Submit）＝交付済。

社員の情報・雇用契約・発令から内容を作り、確定時に記載事項を検査して、交付した版を PDF で保存する。
書面以外での交付は本人の希望の記録を必須にする。交付後の訂正は取消＋修正版で行い、確定した記録は削除できない。
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, date_diff, getdate, now_datetime

from japan_hr_compliance.jp_hr_core import certificate as cert
from japan_hr_compliance.jp_hr_core.consent import CERTIFICATE, get_consent_record

PAPER = "書面交付"


class JPHRCertificate(Document):
	def validate(self):
		if not self.issuer:
			self.issuer = frappe.db.get_single_value("JP HR Settings", "certificate_issuer") or ""
		getattr(self, "_validate_" + {
			cert.ENROLLMENT: "enrollment", cert.RETIREMENT: "retirement", cert.NON_RENEWAL: "non_renewal",
			cert.TRANSFER: "order", cert.APPOINTMENT: "order",
		}[self.certificate_type])()
		self.set_electronic_request()

	def _fill_from_employee(self):
		values = cert.employee_values(self.employee)
		self.date_of_joining, self.relieving_date = values["date_of_joining"], values["relieving_date"]
		for field in ("department_text", "position_text", "job_text", "period_text", "reason_text"):
			if not (self.get(field) or "").strip() and values.get(field):
				self.set(field, values[field])

	def _validate_enrollment(self):
		self._fill_from_employee()
		if self.relieving_date and getdate(self.relieving_date) < getdate(self.issue_date):
			frappe.throw(_("{0} は {1} に退職しています。在籍証明書ではなく退職証明書を作ってください。").format(
				self.employee_name, self.relieving_date))

	def _validate_retirement(self):
		self._fill_from_employee()
		if not self.relieving_date:
			frappe.throw(_("従業員の退職日が登録されていません。"))
		if not any(cint(self.get(show)) for show, _text, _label in cert.RETIREMENT_ITEMS):
			frappe.throw(_("記載する事項を選んでください（本人が請求した事項だけを記載します）。"))

	def _validate_non_renewal(self):
		if not self.contract:
			frappe.throw(_("満了する雇用契約を選んでください。"))
		contract = frappe.get_doc("JP Employment Contract", self.contract)
		if contract.employee != self.employee or contract.docstatus != 1 or not cint(contract.fixed_term):
			frappe.throw(_("この従業員の確定済みの有期契約を選んでください。"))
		self.contract_end = contract.contract_end
		required, basis = cert.advance_notice(contract)
		self.advance_notice_required = 1 if required else 0
		days = date_diff(self.contract_end, self.issue_date)
		self.notice_warning = (
			_("{0}のため、満了日の {1} 日前までの予告が必要です。交付日は満了日の {2} 日前です。").format(
				basis, cert.ADVANCE_NOTICE_DAYS, days)
			if required and days < cert.ADVANCE_NOTICE_DAYS else None
		)

	def _validate_order(self):
		if not self.personnel_order:
			frappe.throw(_("発令を選んでください。"))
		order = frappe.db.get_value("JP Personnel Order", self.personnel_order, ["employee", "docstatus"], as_dict=True)
		if not order or order.employee != self.employee or order.docstatus != 1:
			frappe.throw(_("この従業員の確定済みの発令を選んでください。"))
		values = cert.order_values(self.personnel_order)
		self.effective_date, self.order_type = values["effective_date"], values["order_type"]
		if not (self.order_text or "").strip():
			self.order_text = values["order_text"]
		if not (self.change_text or "").strip():
			self.change_text = values["change_text"]

	def set_electronic_request(self):
		record = get_consent_record(self.employee, CERTIFICATE, self.issue_date)
		agreed = bool(record and record.status == "同意")
		self.electronic_request = 1 if agreed else 0
		self.consent_record = record.name if agreed else None

	def before_submit(self):
		if self.certificate_type == cert.RETIREMENT:
			missing = [label for show, text, label in cert.RETIREMENT_ITEMS
				if cint(self.get(show)) and not (self.get(text) or "").strip()]
			if missing:
				frappe.throw(_("記載する事項の内容を入力してください：{0}").format("、".join(missing)))
		if self.method != PAPER and not self.electronic_request:
			frappe.throw(_("書面以外で交付するには、本人の電子交付の希望の記録が必要です。"), title=_("電子交付の希望がありません"))

	def on_submit(self):
		self.attach_pdf()

	def attach_pdf(self):
		from frappe.utils.pdf import get_pdf

		html = frappe.render_template("japan_hr_compliance/templates/jp_hr_certificate.html", {"doc": self})
		pdf = get_pdf(f'<html><head><meta charset="utf-8"></head><body>{html}</body></html>')
		file = frappe.get_doc({
			"doctype": "File", "file_name": f"{self.name}_{getdate(self.issue_date)}.pdf", "attached_to_doctype": self.doctype,
			"attached_to_name": self.name, "attached_to_field": "pdf", "is_private": 1, "content": pdf,
		})
		file.flags.ignore_permissions = True
		file.insert()
		self.db_set("pdf", file.file_url)

	def on_trash(self):
		if self.docstatus != 0:
			frappe.throw(_("交付した証明書・通知書は削除できません（電磁的記録の保存）。"), frappe.PermissionError)


@frappe.whitelist()
def make_from_order(personnel_order, certificate_type=cert.APPOINTMENT):
	"""発令から辞令・異動通知書の下書きを作る。"""
	frappe.has_permission("JP HR Certificate", "create", throw=True)
	if certificate_type not in (cert.TRANSFER, cert.APPOINTMENT):
		frappe.throw(_("発令から作れるのは異動通知書と辞令です。"))
	employee = frappe.db.get_value("JP Personnel Order", personnel_order, "employee")
	doc = frappe.get_doc({"doctype": "JP HR Certificate", "certificate_type": certificate_type, "employee": employee,
		"personnel_order": personnel_order})
	doc.insert()
	return doc.name


@frappe.whitelist(methods=["POST"])
def request_certificate(certificate_type, purpose=None, items=None):
	"""従業員ポータルから、本人が在籍証明書・退職証明書を請求する（人事が内容を確かめて交付する）。"""
	from japan_hr_compliance.jp_hr_core.consent import employee_for_session_including_left

	if certificate_type not in cert.PORTAL_TYPES:
		frappe.throw(_("ポータルから請求できるのは在籍証明書と退職証明書です。"))
	employee = employee_for_session_including_left()
	values = {"doctype": "JP HR Certificate", "certificate_type": certificate_type, "employee": employee,
		"purpose": (purpose or "").strip()[:500], "requested_by_employee": 1, "requested_on": now_datetime(),
		"method": PAPER}
	if certificate_type == cert.RETIREMENT:
		if not cert.can_claim_retirement(employee):
			frappe.throw(_("退職証明書は、退職日が決まってから退職後 2 年までの間に請求できます。"))
		chosen = set(frappe.parse_json(items) if isinstance(items, str) else (items or []))
		shows = {show for show, _text, _label in cert.RETIREMENT_ITEMS}
		if not chosen & shows:
			frappe.throw(_("記載してほしい事項を選んでください。"))
		values.update({show: 1 for show in chosen & shows})
	elif frappe.db.get_value("Employee", employee, "status") == "Left":
		frappe.throw(_("退職した方は在籍証明書を請求できません。退職証明書を請求してください。"))
	doc = frappe.get_doc(values)
	doc.flags.ignore_permissions = True
	doc.insert()  # 記載する内容は人事が確かめて入れ、交付（確定）のときに検査する
	return doc.name
