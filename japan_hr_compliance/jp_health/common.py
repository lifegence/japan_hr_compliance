"""健康診断・ストレスチェックの管理（労働安全衛生法 66 条・66 条の 10）。

- 対象者：基準日の雇用契約が「常時使用する労働者」に当たる在籍者（期間の定めがないか 1 年以上使用の見込みがあり、
  週の所定労働時間が通常の労働者の 4 分の 3 以上。平成 26 年 7 月 24 日基発 0724 第 2 号）
- 結果は要配慮個人情報。健康診断の結果は「健康管理担当（JP Health Officer）」と本人だけが見られる。
  ストレスチェックの個人の結果は「ストレスチェック実施者（JP Stress Check Implementer）」と本人だけが見られる
"""

import json
import os

import frappe
from frappe import _
from frappe.utils import add_months, add_years, cint, date_diff, flt, getdate

from japan_hr_compliance.jp_hr_core.contract import get_contract_at
from japan_hr_compliance.jp_hr_core.workplace import get_standard_condition
from japan_hr_compliance.jp_leave.utils import employee_user, notify

HEALTH_OFFICER = "JP Health Officer"
STRESS_IMPLEMENTER = "JP Stress Check Implementer"
CHECKUP, STRESS = "JP Health Checkup", "JP Stress Check"
PERIODIC, HIRING, SPECIFIC = "定期健康診断", "雇入時の健康診断", "特定業務従事者の健康診断"
ROUTINE_TYPES = (PERIODIC, HIRING, SPECIFIC)
DONE, PLANNED, MISSED = "受診済み", "予定", "未受診"
NEEDS_FOLLOWUP = ("要再検査", "要精密検査", "要治療")
DUE_SOON_DAYS = 30

with open(os.path.join(os.path.dirname(__file__), "checkup_items.json"), encoding="utf-8") as f:
	CHECKUP_ITEMS = [tuple(x) for x in json.load(f)]


def is_regular_worker(employee, on_date):
	"""基準日に「常時使用する労働者」に当たるかと、その理由を返す。"""
	c = get_contract_at(employee, on_date)
	if not c:
		return False, _("基準日に有効な雇用契約がありません")
	if c.fixed_term:
		long_enough = c.contract_start and c.contract_end and date_diff(c.contract_end, c.contract_start) >= 364
		renewable = c.renewal in ("自動的に更新する", "更新する場合がある")
		if not (long_enough or renewable):
			return False, _("有期契約で 1 年以上使用する見込みがありません")
	std = get_standard_condition(c.company, c.workplace, c.job_category, on_date)
	if std and flt(c.weekly_hours) and flt(std.weekly_hours) and flt(c.weekly_hours) < flt(std.weekly_hours) * 0.75:
		return False, _("週の所定労働時間が通常の労働者の 4 分の 3 未満です")
	return True, None


def workplace_of(employee, on_date):
	c = get_contract_at(employee, on_date)
	return c.workplace if c else None


def active_employees(company, on_date, workplace=None):
	on_date = getdate(on_date)
	rows = frappe.get_all("Employee", filters={"company": company, "date_of_joining": ("<=", on_date)},
		fields=["name", "employee_name", "date_of_joining", "relieving_date", "status", "user_id", "department"], order_by="name")
	out = []
	for r in rows:
		if r.relieving_date and getdate(r.relieving_date) < on_date:
			continue
		if r.status == "Left" and not r.relieving_date:
			continue
		r.workplace = workplace_of(r.name, on_date)
		if workplace and r.workplace != workplace:
			continue
		out.append(r)
	return out


def last_checkup(employee, before=None):
	filters = {"employee": employee, "status": DONE, "checkup_type": ("in", ROUTINE_TYPES)}
	if before:
		filters["checkup_date"] = ("<=", getdate(before))
	rows = frappe.get_all(CHECKUP, filters=filters, fields=["name", "checkup_type", "checkup_date"], order_by="checkup_date desc", limit=1)
	return rows[0] if rows else None


def next_due(employee, joining, on_date):
	"""次の健康診断の期限と種類。定期は前回から 1 年、特定業務従事者は 6 か月（安衛則 44 条・45 条）。"""
	last = last_checkup(employee, on_date)
	if not last:
		return getdate(joining), HIRING, None
	if last.checkup_type == SPECIFIC:
		return add_months(last.checkup_date, 6), SPECIFIC, last
	return add_years(last.checkup_date, 1), PERIODIC, last


def due_state(due, on_date):
	days = date_diff(due, on_date)
	if days < 0:
		return _("期限超過")
	if days <= DUE_SOON_DAYS:
		return _("期限が近い")
	return _("余裕あり")


def checkup_targets(company, on_date, workplace=None, only_due=False):
	on_date = getdate(on_date)
	out = []
	for e in active_employees(company, on_date, workplace):
		regular, _reason = is_regular_worker(e.name, on_date)
		if not regular:
			continue
		due, kind, last = next_due(e.name, e.date_of_joining, on_date)
		state = due_state(due, on_date)
		if only_due and date_diff(due, on_date) > DUE_SOON_DAYS:
			continue
		planned = frappe.get_all(CHECKUP, filters={"employee": e.name, "status": PLANNED},
			fields=["name", "scheduled_date", "last_reminded_on", "reminder_count"], order_by="creation desc", limit=1)
		p = planned[0] if planned else frappe._dict()
		out.append(frappe._dict(employee=e.name, employee_name=e.employee_name, workplace=e.workplace, department=e.department,
			user_id=e.user_id, last_checkup_date=last.checkup_date if last else None, next_type=kind, due_date=due, state=state,
			planned=p.get("name"), scheduled_date=p.get("scheduled_date"), last_reminded_on=p.get("last_reminded_on"),
			reminder_count=cint(p.get("reminder_count"))))
	return out


def _check_officer():
	if not ({HEALTH_OFFICER, "System Manager"} & set(frappe.get_roles())):
		frappe.throw(_("健康管理担当だけが行えます"), frappe.PermissionError)


@frappe.whitelist()
def send_checkup_reminders(company, on_date=None, workplace=None):
	"""期限が近い・過ぎた対象者に案内・督促を送る。予定の記録がなければ作る。

	Returns: 通知した人数（notified）と、ユーザーがなく通知できなかった人数（no_user）。紙で配る人の数として使う。
	"""
	_check_officer()
	on_date = getdate(on_date or frappe.utils.today())
	sent = no_user = 0
	for t in checkup_targets(company, on_date, workplace, only_due=True):
		name = t.planned
		if not name:
			name = frappe.get_doc({"doctype": CHECKUP, "employee": t.employee, "workplace": t.workplace, "checkup_type": t.next_type,
				"status": PLANNED}).insert(ignore_permissions=True).name
		when = _("期限：{0}").format(frappe.format(t.due_date, {"fieldtype": "Date"}))
		subject = (_("健康診断の受診をお願いします（{0}）") if t.state != _("期限超過") else _("健康診断の期限を過ぎています。受診してください（{0}）")).format(when)
		if notify([t.user_id], subject, CHECKUP, name):
			sent += 1
		else:
			no_user += 1
		frappe.db.set_value(CHECKUP, name, {"last_reminded_on": on_date, "reminder_count": t.reminder_count + 1}, update_modified=False)
	return {"notified": sent, "no_user": no_user}


@frappe.whitelist()
def start_stress_check(company, fiscal_year, workplace=None, on_date=None):
	"""その年度のストレスチェックの対象者に受検の記録を作り、案内する（1 年以内ごとに 1 回、安衛則 52 条の 9）。"""
	if not ({STRESS_IMPLEMENTER, HEALTH_OFFICER, "System Manager"} & set(frappe.get_roles())):
		frappe.throw(_("ストレスチェックの実施者・健康管理担当だけが行えます"), frappe.PermissionError)
	fiscal_year = cint(fiscal_year)
	on_date = getdate(on_date or frappe.utils.today())
	created = reminded = 0
	for e in active_employees(company, on_date, workplace):
		if not is_regular_worker(e.name, on_date)[0]:
			continue
		existing = frappe.db.get_value(STRESS, {"employee": e.name, "fiscal_year": fiscal_year}, ["name", "status"], as_dict=True)
		if existing and existing.status != "案内済み":
			continue
		if existing:
			name, subject = existing.name, _("ストレスチェックを受検してください（{0} 年度）").format(fiscal_year)
		else:
			name = frappe.get_doc({"doctype": STRESS, "employee": e.name, "workplace": e.workplace, "fiscal_year": fiscal_year}).insert(
				ignore_permissions=True).name
			subject, created = _("ストレスチェックのご案内（{0} 年度）").format(fiscal_year), created + 1
		notify([e.user_id], subject, STRESS, name)
		frappe.db.set_value(STRESS, name, "last_reminded_on", on_date, update_modified=False)
		reminded += 1
	return {"created": created, "notified": reminded}


# --- 権限：本人の分だけ（担当者は全員分） ---

def _self_condition(doctype, user):
	user = user or frappe.session.user
	roles = set(frappe.get_roles(user))
	allowed = {HEALTH_OFFICER, "System Manager"} | ({STRESS_IMPLEMENTER} if doctype == STRESS else set())
	if roles & allowed:
		return ""
	emp = frappe.db.get_value("Employee", {"user_id": user}, "name")
	return f"`tab{doctype}`.employee = {frappe.db.escape(emp or '')}"


def checkup_query(user=None):
	return _self_condition(CHECKUP, user)


def stress_query(user=None):
	return _self_condition(STRESS, user)


def _has_permission(doc, ptype, user, doctype):
	user = user or frappe.session.user
	if not _self_condition(doctype, user):
		return True
	return ptype in ("read", "print") and employee_user(doc.employee) == user


def checkup_permission(doc, ptype=None, user=None):
	return _has_permission(doc, ptype, user, CHECKUP)


def stress_permission(doc, ptype=None, user=None):
	return _has_permission(doc, ptype, user, STRESS)


def headcount(company, workplace, on_date):
	return len(active_employees(company, on_date, workplace))


