"""定期健康診断結果報告書（様式第 6 号、労働安全衛生規則 52 条）の記入用データ。

常時 50 人以上の労働者を使用する事業場が、所轄の労働基準監督署長に提出する。個人は出さず、人数だけを集計する。
"""

import frappe
from frappe import _
from frappe.utils import getdate

from japan_hr_compliance.jp_health.common import (
	CHECKUP,
	CHECKUP_ITEMS,
	DONE,
	NEEDS_FOLLOWUP,
	headcount,
)


def compute(company, workplace, from_date, to_date, checkup_type):
	recs = frappe.get_all(CHECKUP, filters={"company": company, "workplace": workplace, "status": DONE, "checkup_type": checkup_type,
		"checkup_date": ("between", (getdate(from_date), getdate(to_date)))}, fields=["*"])
	# 同じ人が期間中に 2 回受けたときは新しい方だけ数える
	latest = {}
	for r in sorted(recs, key=lambda r: r.checkup_date):
		latest[r.employee] = r
	recs = list(latest.values())
	enrolled = headcount(company, workplace, to_date)
	out = frappe._dict(enrolled=enrolled, examined=len(recs), items=[],
		with_findings=sum(1 for r in recs if r.any_finding),
		doctor_instructed=sum(1 for r in recs if r.judgment in NEEDS_FOLLOWUP),
		institutions=sorted({r.institution for r in recs if r.institution}),
		dates=(min((r.checkup_date for r in recs), default=None), max((r.checkup_date for r in recs), default=None)))
	for fn, label in CHECKUP_ITEMS:
		out["items"].append(frappe._dict(item=label, done=sum(1 for r in recs if r.get(f"{fn}_done")),
			findings=sum(1 for r in recs if r.get(f"{fn}_done") and r.get(f"{fn}_finding"))))
	return out


def execute(filters=None):
	f = frappe._dict(filters or {})
	d = compute(f.company, f.workplace, f.from_date, f.to_date, f.checkup_type or "定期健康診断")
	columns = [
		{"fieldname": "item", "label": _("項目"), "fieldtype": "Data", "width": 260},
		{"fieldname": "done", "label": _("実施者数・人数"), "fieldtype": "Int", "width": 130},
		{"fieldname": "findings", "label": _("有所見者数"), "fieldtype": "Int", "width": 110},
	]
	fmt = lambda x: frappe.format(x, {"fieldtype": "Date"}) if x else ""
	rows = [
		{"item": _("健診年月日"), "done": None, "findings": None, "note": f"{fmt(d.dates[0])} 〜 {fmt(d.dates[1])}"},
		{"item": _("在籍労働者数"), "done": d.enrolled},
		{"item": _("受診労働者数"), "done": d.examined},
	] + [dict(x) for x in d["items"]] + [
		{"item": _("所見のあった者の人数"), "done": d.with_findings},
		{"item": _("医師の指示人数"), "done": d.doctor_instructed},
	]
	columns.append({"fieldname": "note", "label": _("備考"), "fieldtype": "Data", "width": 260})
	rows[0]["note"] = rows[0]["note"] + ("　" + _("健診機関：") + "、".join(d.institutions) if d.institutions else "")
	message = None
	if d.enrolled < 50:
		message = _("在籍労働者数が 50 人未満のため、この事業場には提出の義務がありません")
	return columns, rows, message
