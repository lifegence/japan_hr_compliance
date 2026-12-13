"""残業の事前申請（JP Overtime Request）。

状態：下書き → 申請中 →（承認｜差戻し｜却下）。差戻しは本人が直して申請し直せる。承認・却下で確定（Submit）し、
承認したものを取り消すと「取消」になる。承認・差戻し・却下は承認者（既定は本人の上長）と人事担当だけができ、
本人は自分の申請を承認できない。申請中は内容を変えられない（本人が取り下げてから直す）。
"""

from datetime import timedelta

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate, now_datetime, to_timedelta, today

from japan_hr_compliance.jp_attendance import overtime_request as ot
from japan_hr_compliance.jp_leave.utils import employee_user, manager_user, notify

HR_ROLES = ("HR Manager", "JP HR User", "System Manager")
LOCKED_FIELDS = ("employee", "work_date", "planned_start", "planned_end", "break_minutes", "reason", "approver")


def is_hr(user=None):
	return bool(set(frappe.get_roles(user or frappe.session.user)) & set(HR_ROLES))


class JPOvertimeRequest(Document):
	def validate(self):
		self.check_owner()
		self.check_locked()
		if not self.approver:
			self.approver = manager_user(self.employee)
		if self.approver and self.approver == employee_user(self.employee):
			frappe.throw(_("本人を承認者にはできません。"))
		self.set_hours()
		self.set_checks()

	def check_owner(self):
		"""本人の申請か、人事担当が作るものだけ受け付ける。"""
		if self.flags.decision or is_hr():
			return
		if employee_user(self.employee) != frappe.session.user:
			frappe.throw(_("自分の残業だけ申請できます。"), frappe.PermissionError)

	def check_locked(self):
		if self.is_new() or self.flags.decision:
			return
		before = self.get_doc_before_save()
		if before and before.status == ot.PENDING and any(self.get(f) != before.get(f) for f in LOCKED_FIELDS):
			frappe.throw(_("申請中は内容を変えられません。取り下げてから直してください。"))

	def set_hours(self):
		start = to_timedelta(self.planned_start)
		end = to_timedelta(self.planned_end)
		if end <= start:
			end += timedelta(days=1)
		hours = (end - start).total_seconds() / 3600 - flt(self.break_minutes) / 60
		if hours <= 0:
			frappe.throw(_("予定の時間がありません。開始・終了・休憩を確かめてください。"))
		self.planned_hours = round(hours, 2)

	def set_checks(self):
		from japan_hr_compliance.jp_attendance import alerts
		from japan_hr_compliance.jp_attendance.doctype.jp_overtime_agreement.jp_overtime_agreement import agreement_for
		from japan_hr_compliance.jp_hr_core.contract import get_contract_at

		self.day_type = ot.day_info(self.employee, self.work_date)[0]
		contract = get_contract_at(self.employee, self.work_date)
		agreement = agreement_for(self.company, contract.workplace if contract else None, self.work_date)
		warnings = []
		self.agreement = agreement.name if agreement else None
		self.month_hours = self.monthly_limit = 0
		if not agreement:
			warnings.append(_("この日に有効な 36 協定がありません。法定労働時間を超える労働と休日労働はさせられません。"))
		elif contract and contract.is_manager:
			warnings.append(_("管理監督者です（労働時間の上限の対象外）。"))
		else:
			# 前日までの実績で数える。申請の日の月にまだ実績がなければ 0
			as_of = min(getdate(self.work_date), getdate(today()))
			status = alerts.month_status(self.employee, agreement, as_of, contract=contract)
			work_month = (getdate(self.work_date).year, getdate(self.work_date).month)
			overtime, holiday = status.months[status.current] if status.current == work_month else (0.0, 0.0)
			self.month_hours = round(overtime + holiday, 2)
			self.monthly_limit = flt(agreement.monthly_limit)
			if self.monthly_limit and overtime + self.planned_hours > self.monthly_limit:
				warnings.append(_("この残業を足すと、今月の時間外労働が協定の月の限度時間（{0} 時間）を超えるおそれがあります。").format(
					self.monthly_limit))
		self.warning = "\n".join(warnings) or None

	def before_submit(self):
		if self.status not in (ot.APPROVED, ot.REJECTED):
			frappe.throw(_("確定するのは、承認または却下したときです。"))

	def on_cancel(self):
		self.db_set("status", ot.CANCELLED)

	def on_trash(self):
		if self.docstatus == 0 and self.status == ot.PENDING and not is_hr():
			frappe.throw(_("申請中は削除できません。取り下げてから削除してください。"))

	# --- 状態の変更 -----------------------------------------------------------------------------------
	def _set(self, status, **values):
		self.flags.decision = True
		self.status = status
		self.update(values)

	def can_decide(self, user=None):
		user = user or frappe.session.user
		if user == employee_user(self.employee):
			return False
		return user == self.approver or is_hr(user)


def _load(name):
	doc = frappe.get_doc(ot.DOCTYPE, name)
	doc.check_permission("read")
	return doc


@frappe.whitelist(methods=["POST"])
def apply(name):
	"""本人（または人事担当）が申請する。承認者に知らせ、承認者が開けるよう共有する。"""
	doc = _load(name)
	if doc.docstatus != 0 or doc.status not in (ot.DRAFT, ot.RETURNED):
		frappe.throw(_("下書きか差戻しの申請だけ申請できます。"))
	doc.check_permission("write")
	if not doc.approver:
		frappe.throw(_("承認者が決まっていません。従業員の上長（報告先）を登録するか、承認者を選んでください。"))
	doc._set(ot.PENDING, applied_on=now_datetime())
	doc.save()
	frappe.share.add_docshare(ot.DOCTYPE, doc.name, doc.approver, read=1, flags={"ignore_share_permission": True}, notify=0)
	subject = _("残業の申請：{0}（{1}・{2} 時間）").format(doc.employee_name, doc.work_date, doc.planned_hours)
	notify([doc.approver], subject, ot.DOCTYPE, doc.name, subject)
	return doc.status


@frappe.whitelist(methods=["POST"])
def withdraw(name):
	"""本人が申請中の申請を取り下げ、下書きに戻す。"""
	doc = _load(name)
	if doc.docstatus != 0 or doc.status != ot.PENDING:
		frappe.throw(_("申請中の申請だけ取り下げられます。"))
	doc.check_permission("write")
	doc._set(ot.DRAFT)
	doc.save()
	return doc.status


@frappe.whitelist(methods=["POST"])
def decide(name, action, comment=None):
	"""承認者（または人事担当）が承認・差戻し・却下する。"""
	doc = frappe.get_doc(ot.DOCTYPE, name)
	if not doc.can_decide():
		frappe.throw(_("この申請を判断できるのは承認者と人事担当です（本人は判断できません）。"), frappe.PermissionError)
	if doc.docstatus != 0 or doc.status != ot.PENDING:
		frappe.throw(_("申請中の申請だけ判断できます。"))
	comment = (comment or "").strip()
	if action in (ot.RETURNED, ot.REJECTED) and not comment:
		frappe.throw(_("差戻し・却下の理由を書いてください。"))
	if action not in (ot.APPROVED, ot.RETURNED, ot.REJECTED):
		frappe.throw(_("判断は承認・差戻し・却下のどれかです。"))
	doc._set(action, approver_comment=comment or None, decided_by=frappe.session.user, decided_on=now_datetime())
	doc.flags.ignore_permissions = True
	if action == ot.RETURNED:
		doc.save()
	else:
		doc.submit()
	subject = _("残業の申請が{0}されました：{1}（{2} 時間）").format(_(action), doc.work_date, doc.planned_hours)
	notify([employee_user(doc.employee), doc.owner], subject, ot.DOCTYPE, doc.name, comment or subject)
	return doc.status


@frappe.whitelist()
def actual(name):
	"""申請と実績の照合（承認した時間・実績・差・判定）。"""
	doc = _load(name)
	approved, actual_hours, diff, result = ot.compare(doc.employee, doc.work_date)
	return {"approved": approved, "actual": actual_hours, "diff": diff, "result": _(result) if result else None}
