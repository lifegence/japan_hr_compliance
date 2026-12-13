"""心理的な負担の程度を把握するための検査結果等報告書（様式第 6 号の 3、労働安全衛生規則 52 条の 21）の記入用データ。

常時 50 人以上の労働者を使用する事業場が、1 年以内ごとに 1 回提出する。個人の結果は使わず、人数だけを数える。
"""

import frappe
from frappe import _

from japan_hr_compliance.jp_health.common import STRESS, headcount


def compute(company, workplace, fiscal_year):
	rows = frappe.get_all(STRESS, filters={"company": company, "workplace": workplace, "fiscal_year": int(fiscal_year)},
		fields=["status", "taken_on", "interview_on"])
	taken = [r for r in rows if r.status == "受検済み"]
	dates = sorted(r.taken_on for r in taken if r.taken_on)
	return frappe._dict(enrolled=headcount(company, workplace, dates[-1] if dates else frappe.utils.today()), invited=len(rows),
		taken=len(taken), interviewed=sum(1 for r in rows if r.interview_on), dates=(dates[0], dates[-1]) if dates else (None, None))


def execute(filters=None):
	f = frappe._dict(filters or {})
	d = compute(f.company, f.workplace, f.fiscal_year)
	fmt = lambda x: frappe.format(x, {"fieldtype": "Date"}) if x else ""
	columns = [
		{"fieldname": "item", "label": _("項目"), "fieldtype": "Data", "width": 300},
		{"fieldname": "value", "label": _("人数"), "fieldtype": "Int", "width": 110},
		{"fieldname": "note", "label": _("備考"), "fieldtype": "Data", "width": 300},
	]
	rows = [
		{"item": _("検査実施年月"), "note": f"{fmt(d.dates[0])} 〜 {fmt(d.dates[1])}"},
		{"item": _("在籍労働者数"), "value": d.enrolled},
		{"item": _("検査を受けた労働者数"), "value": d.taken, "note": _("案内した人数：{0}").format(d.invited)},
		{"item": _("面接指導を受けた労働者数"), "value": d.interviewed},
		{"item": _("集団ごとの分析の実施の有無"), "note": _("報告書に記入してください（このシステムでは集計しません）")},
		{"item": _("検査を実施した者・面接指導を実施した医師"), "note": _("報告書に記入してください")},
	]
	message = _("在籍労働者数が 50 人未満のため、この事業場には提出の義務がありません") if d.enrolled < 50 else None
	return columns, rows, message
