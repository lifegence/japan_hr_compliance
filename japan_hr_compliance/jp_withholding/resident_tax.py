"""住民税の特別徴収（JP Resident Tax）。

- 年度（6 月〜翌年 5 月）ごとに、市区町村から届いた特別徴収税額の通知の月ごとの額を持つ
- 給与明細の支払日（posting_date）の月の額を控除する。賞与からは控除しない
- 退職時に「一括徴収」を選んだ従業員は、退職日を含む明細で、その月から 5 月までの残りを一括で控除する
- 通知の取込：CSV（import_notices）
"""

from __future__ import annotations

import csv
import io

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

DOCTYPE = "JP Resident Tax"
LUMP_SUM = "一括徴収"


def fiscal_year_of(d) -> int:
	d = getdate(d)
	return d.year if d.month >= 6 else d.year - 1


def fiscal_months(fiscal_year) -> list[str]:
	y = cint(fiscal_year)
	return [f"{y}-{m:02d}" for m in range(6, 13)] + [f"{y + 1}-{m:02d}" for m in range(1, 6)]


def month_key(d) -> str:
	d = getdate(d)
	return f"{d.year}-{d.month:02d}"


class Amount(frappe._dict):
	pass


def amount_for(slip, emp, pay_date) -> Amount:
	name = frappe.db.get_value(DOCTYPE, {"employee": slip.employee, "fiscal_year": fiscal_year_of(pay_date)}, "name")
	if not name:
		return Amount(amount=0, note="")
	rows = frappe.get_all("JP Resident Tax Month", filters={"parent": name, "parenttype": DOCTYPE},
		fields=["month", "amount", "collected"], order_by="month asc")
	key = month_key(pay_date)
	relieving = emp.get("relieving_date")
	leaving_here = (relieving and slip.start_date and slip.end_date
		and getdate(slip.start_date) <= getdate(relieving) <= getdate(slip.end_date))
	if leaving_here and emp.get("jp_resident_tax_on_leave") == LUMP_SUM:
		rest = [r for r in rows if r.month >= key and not cint(r.collected)]
		amount = sum(flt(r.amount) for r in rest)
		return Amount(amount=amount, months=[r.month for r in rest],
			note=f"住民税：退職による一括徴収 {amount:,.0f} 円（{rest[0].month}〜{rest[-1].month}）" if rest else "")
	row = next((r for r in rows if r.month == key), None)
	if not row:
		return Amount(amount=0, note="")
	return Amount(amount=flt(row.amount), months=[key], note=f"住民税：{key} 分 {flt(row.amount):,.0f} 円（{name}）")


def mark_collected(slip, cancel=False):
	"""給与明細の確定・取消で、住民税の月の「徴収済み」を付け外しする。"""
	from japan_hr_compliance.jp_withholding import constants as C
	from japan_hr_compliance.jp_withholding.withholding import component_for

	comp = component_for(C.RESIDENT_TAX)
	if not comp or not slip.posting_date or not any(r.salary_component == comp.name for r in slip.get("deductions")):
		return
	pay_date = getdate(slip.posting_date)
	name = frappe.db.get_value(DOCTYPE, {"employee": slip.employee, "fiscal_year": fiscal_year_of(pay_date)}, "name")
	if not name:
		return
	emp = frappe.db.get_value("Employee", slip.employee, ["relieving_date", "jp_resident_tax_on_leave"], as_dict=True)
	if cancel:
		months = [m for m in (slip.get("jp_resident_tax_months") or "").split(",") if m]
	else:
		months = amount_for(slip, emp, pay_date).get("months") or []
		slip.db_set("jp_resident_tax_months", ",".join(months), update_modified=False)
	for month in months:
		frappe.db.set_value("JP Resident Tax Month", {"parent": name, "parenttype": DOCTYPE, "month": month},
			"collected", 0 if cancel else 1, update_modified=False)


# ---------------------------------------------------------------------------
# 通知の取込
# ---------------------------------------------------------------------------

COLUMNS = {"従業員": "employee", "年税額": "annual_amount", "6月分": "first_month_amount", "7月分": "monthly_amount",
	"市区町村コード": "municipality_code", "市区町村": "municipality", "指定番号": "designation_no"}
MONTH_COLUMNS = {f"{m}月分": m for m in (6, 7, 8, 9, 10, 11, 12, 1, 2, 3, 4, 5)}


def parse_notices(content: str, fiscal_year) -> list[dict]:
	"""CSV（1 行目が見出し）を JP Resident Tax の値の一覧にする。

	必須の列：従業員（従業員 ID）、年税額、6月分、7月分。任意：8月分〜5月分（変更通知などで月ごとに違うとき）、
	市区町村コード、市区町村、指定番号。
	"""
	reader = csv.DictReader(io.StringIO(content.lstrip("﻿")))
	missing = [c for c in ("従業員", "年税額", "6月分", "7月分") if c not in (reader.fieldnames or [])]
	if missing:
		frappe.throw(_("CSV に列がありません：{0}").format("、".join(missing)))
	months = fiscal_months(fiscal_year)
	out = []
	for i, raw in enumerate(reader, 2):
		row = {k.strip(): (v or "").strip().replace(",", "") for k, v in raw.items() if k}
		if not row.get("従業員"):
			continue
		if not frappe.db.exists("Employee", row["従業員"]):
			frappe.throw(_("{0} 行目：従業員 {1} がありません。").format(i, row["従業員"]))
		values = {field: row.get(col) for col, field in COLUMNS.items() if row.get(col)}
		values["fiscal_year"] = cint(fiscal_year)
		amounts = []
		for month in months:
			m = int(month[-2:])
			col = f"{m}月分"
			if row.get(col):
				amounts.append(flt(row[col]))
			else:
				amounts.append(flt(row["6月分"]) if m == 6 else flt(row["7月分"]))
		values["months"] = [{"month": mo, "amount": a} for mo, a in zip(months, amounts)]
		out.append(values)
	return out


@frappe.whitelist()
def import_notices(fiscal_year, file_url=None, content=None):
	"""特別徴収税額の通知（CSV）を取り込む。既にある従業員・年度は、まだ徴収していない月の額を置き換える。"""
	frappe.only_for(("System Manager", "HR Manager", "JP Payroll User"))
	if file_url and not content:
		content = frappe.get_doc("File", {"file_url": file_url}).get_content()
		if isinstance(content, bytes):
			for enc in ("utf-8-sig", "cp932"):
				try:
					content = content.decode(enc)
					break
				except UnicodeDecodeError:
					continue
	created, updated = [], []
	for values in parse_notices(content or "", fiscal_year):
		name = frappe.db.get_value(DOCTYPE, {"employee": values["employee"], "fiscal_year": values["fiscal_year"]}, "name")
		months = values.pop("months")
		if name:
			doc = frappe.get_doc(DOCTYPE, name)
			doc.update(values)
			done = {r.month: r for r in doc.months if cint(r.collected)}
			doc.set("months", [done.get(m["month"]) or m for m in months])
			doc.save()
			updated.append(doc.name)
		else:
			doc = frappe.get_doc({"doctype": DOCTYPE, **values, "months": months}).insert()
			created.append(doc.name)
	return {"created": created, "updated": updated}
