"""給与明細の交付と、給与の振込データ（全銀フォーマット）。

- 交付：給与明細の電子交付を承諾した従業員にはメールで PDF を送る（所得税法 第231条第2項・労基法 第24条の運用）。
  承諾がない・メールの宛先がない従業員は書面交付の対象として返す
- 振込：口座振込に同意した従業員の差引支給額を、登録した口座（振込順位・定額）に分け、給与振込・賞与振込のデータを作る。
  同意がない従業員は現金払いの対象として返す。データの作成には japan_banking（全銀フォーマット）が必要
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate, now_datetime

from japan_hr_compliance.jp_hr_core import consent
from japan_hr_compliance.jp_payroll import constants as C
from japan_hr_compliance.jp_payroll.doctype.jp_payroll_settings.jp_payroll_settings import (
	get_settings,
)

SLIP = "Salary Slip"


def submitted_slips(payroll_entry=None, slips=None):
	filters = {"docstatus": 1}
	if slips:
		filters["name"] = ("in", frappe.parse_json(slips) if isinstance(slips, str) else slips)
	else:
		filters["payroll_entry"] = payroll_entry
	return frappe.get_all(SLIP, filters=filters,
		fields=["name", "employee", "employee_name", "company", "start_date", "end_date", "posting_date", "net_pay", "rounded_total",
			"jp_delivery"], order_by="employee")


def email_of(employee):
	row = frappe.db.get_value("Employee", employee, ["prefered_email", "user_id", "company_email", "personal_email"], as_dict=True)
	return row and (row.prefered_email or row.user_id or row.company_email or row.personal_email)


@frappe.whitelist()
def deliver_payslips(payroll_entry=None, slips=None, resend=0):
	"""確定した給与明細を交付する。給与計算（Payroll Entry）か給与明細の一覧を渡す。

	{"email": [従業員], "paper": [従業員], "skipped": [従業員]} を返す。
	"""
	if payroll_entry:
		frappe.has_permission("Payroll Entry", "write", doc=payroll_entry, throw=True)
	else:
		frappe.has_permission(SLIP, "write", throw=True)
	result = {"email": [], "paper": [], "skipped": []}
	for slip in submitted_slips(payroll_entry, slips):
		if slip.jp_delivery and not int(resend):
			result["skipped"].append(slip.employee)
			continue
		email = email_of(slip.employee)
		if consent.has_consent(slip.employee, consent.PAYSLIP, slip.posting_date) and email:
			settings = get_settings(slip.company)
			period = getdate(slip.end_date).strftime("%Y年%m月")
			subject = ((settings and settings.payslip_email_subject) or "給与明細のお知らせ（{period}）").format(period=period)
			frappe.sendmail(
				recipients=[email], subject=subject,
				message=_("{0} 様<br><br>{1}分の給与明細を添付します。").format(slip.employee_name, period),
				attachments=[frappe.attach_print(SLIP, slip.name, print_format=C.PRINT_FORMAT, file_name=f"給与明細_{period}")],
				reference_doctype=SLIP, reference_name=slip.name,
			)
			method = C.DELIVERY_EMAIL
			result["email"].append(slip.employee)
		else:
			method = C.DELIVERY_PAPER
			result["paper"].append(slip.employee)
		frappe.db.set_value(SLIP, slip.name, {"jp_delivery": method, "jp_delivered_on": now_datetime()}, update_modified=False)
	return result


@frappe.whitelist()
def make_transfer_file(payroll_entry, transfer_date, kind="給与振込"):
	"""給与振込・賞与振込のデータを作り、給与計算（Payroll Entry）に添付する。"""
	frappe.has_permission("Payroll Entry", "write", doc=payroll_entry, throw=True)
	if kind not in ("給与振込", "賞与振込"):
		frappe.throw(_("振込の種類は「給与振込」か「賞与振込」にしてください。"))
	pe = frappe.get_doc("Payroll Entry", payroll_entry)
	result = build_transfer(pe.company, submitted_slips(payroll_entry), transfer_date, kind)
	prefix = "SALARY" if kind == "給与振込" else "BONUS"
	f = frappe.get_doc({"doctype": "File", "file_name": f"ZENGIN_{prefix}_{payroll_entry}.txt", "content": result.pop("content"),
		"is_private": 1, "attached_to_doctype": "Payroll Entry", "attached_to_name": payroll_entry}).insert(ignore_permissions=True)
	return {**result, "file_url": f.file_url}


def build_transfer(company, slips, transfer_date, kind="給与振込"):
	"""給与明細の差引支給額から全銀フォーマットのデータを作る。{content, count, total, cash} を返す。"""
	try:
		from japan_banking.jp_bank import zengin
		from japan_banking.jp_bank.doctype.jp_bank_transfer.jp_bank_transfer import (
			bank_details,
		)
	except ImportError:
		frappe.throw(_("振込データの作成には japan_banking（全銀フォーマット）が必要です。"))
	settings = get_settings(company)
	if not settings or not settings.bank_account:
		frappe.throw(_("給与計算の設定（JP Payroll Settings）に振込元の口座を入れてください。"))
	own = bank_details(settings.bank_account, _("振込元"))
	head = dict(kind=kind, requester_code=own.requester_code, requester_name=own.holder, transfer_date=getdate(transfer_date),
		bank_code=own.bank_code, bank_name=own.bank_name, branch_code=own.branch_code, branch_name=own.branch_name,
		account_type=own.account_type, account_number=own.account_number)
	rows, cash = [], []
	for slip in slips:
		amount = flt(slip.rounded_total or slip.net_pay)
		if amount <= 0:
			continue
		allocation = consent.get_transfer_allocation(slip.employee, amount, slip.posting_date)
		if not allocation:
			cash.append(slip.employee)
			continue
		for acc in allocation:
			# 金融機関名・支店名は空欄にする（金融機関コード・支店コードで特定される）
			rows.append(dict(bank_code=acc.bank_code, bank_name="", branch_code=acc.branch_code, branch_name="",
				account_type=acc.account_type or "普通", account_number=acc.account_no, payee_name=acc.holder_kana,
				amount=int(flt(acc.amount)), customer_code1=slip.employee[-10:] if slip.employee.isascii() else ""))
	if not rows:
		frappe.throw(_("振込の対象となる給与明細がありません（口座振込の同意と口座の登録を確かめてください）。"))
	try:
		content = zengin.build(head, rows)
	except zengin.ZenginError as e:
		frappe.throw(str(e))
	return {"content": content, "count": len(rows), "total": sum(r["amount"] for r in rows), "cash": cash}
