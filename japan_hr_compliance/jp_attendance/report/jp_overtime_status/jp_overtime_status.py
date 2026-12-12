"""時間外労働の状況（管理者向けの一覧）。

従業員ごとに、当月の時間外労働・休日労働の実績と月末の見込み、協定の年の累計、月の限度時間を超えた回数、
2〜6 か月平均の最大、照合の結果、当月の未打刻の件数を出す。基準日の前日までの勤怠で集計する。
"""

import frappe
from frappe import _
from frappe.utils import add_days, getdate

from japan_hr_compliance.jp_attendance import alerts, calc
from japan_hr_compliance.jp_attendance.doctype.jp_overtime_agreement.jp_overtime_agreement import agreement_for
from japan_hr_compliance.jp_hr_core.contract import get_contract_at


def execute(filters=None):
	filters = frappe._dict(filters or {})
	as_of = getdate(filters.as_of or frappe.utils.today())
	upto = add_days(as_of, -1)
	rows = []
	for emp in frappe.get_all("Employee", filters={"company": filters.company, "status": "Active"},
			fields=["name", "employee_name", "company", "date_of_joining"], order_by="name"):
		contract = get_contract_at(emp.name, upto)
		workplace = contract.workplace if contract else None
		if filters.workplace and workplace != filters.workplace:
			continue
		agreement = agreement_for(emp.company, workplace, upto)
		row = frappe._dict(employee=emp.name, employee_name=emp.employee_name, workplace=workplace,
			agreement=agreement.name if agreement else None)
		if not agreement:
			row.judgement = _("36 協定なし")
		elif contract and contract.is_manager:
			row.judgement = _("管理監督者")
		else:
			flex = contract and contract.working_time_system == "フレックスタイム制"
			st = alerts.month_status(emp.name, agreement, as_of, flex=flex)
			ot, hol = st.months[st.current]
			p_ot, p_hol = st.projected or (ot, hol)
			a = agreement.to_calc()
			row.update(
				overtime=ot, holiday=hol, total=ot + hol, projected_overtime=round(p_ot, 2), projected_total=round(p_ot + p_hol, 2),
				annual=round(sum(st.months[m][0] for m in st.year_months), 2),
				annual_limit=a.special_annual_limit if a.special_clause else a.annual_limit,
				over_count=sum(1 for m in st.year_months if st.months[m][0] > a.monthly_limit),
				average_max=round(max(sum(sum(st.months.get(m, (0, 0))) for m in calc.months_back(*st.current, n)) / n
					for n in range(2, 7)), 2),
			)
			worst = max(st.findings, key=lambda f: calc.LEVELS.index(f.level), default=None)
			row.judgement = worst.level if worst else _("問題なし")
			row.findings = "、".join(sorted({f.type for f in st.findings}))
		if agreement:
			start = upto.replace(day=1)
			row.missing = len(alerts.missing_punches(emp.name, start, upto, emp.date_of_joining)) if upto >= start else 0
		if filters.only_flagged and row.judgement not in calc.LEVELS and not row.get("missing"):
			continue
		rows.append(row)
	return columns(), rows


def columns():
	hours = {"fieldtype": "Float", "precision": 2, "width": 100}
	return [
		{"fieldname": "employee", "label": _("従業員"), "fieldtype": "Link", "options": "Employee", "width": 120},
		{"fieldname": "employee_name", "label": _("氏名"), "fieldtype": "Data", "width": 120},
		{"fieldname": "workplace", "label": _("事業場"), "fieldtype": "Link", "options": "JP Workplace", "width": 130},
		{"fieldname": "judgement", "label": _("判定"), "fieldtype": "Data", "width": 100},
		{"fieldname": "findings", "label": _("該当する上限"), "fieldtype": "Data", "width": 220},
		{"fieldname": "overtime", "label": _("時間外（当月）"), **hours},
		{"fieldname": "holiday", "label": _("休日労働（当月）"), **hours},
		{"fieldname": "projected_overtime", "label": _("時間外（月末見込み）"), **hours},
		{"fieldname": "projected_total", "label": _("時間外＋休日（月末見込み）"), **hours, "width": 140},
		{"fieldname": "annual", "label": _("時間外（協定の年の累計）"), **hours, "width": 140},
		{"fieldname": "annual_limit", "label": _("年の上限"), **hours},
		{"fieldname": "over_count", "label": _("月の限度時間を超えた回数"), "fieldtype": "Int", "width": 140},
		{"fieldname": "average_max", "label": _("2〜6か月平均（最大）"), **hours, "width": 130},
		{"fieldname": "missing", "label": _("未打刻（当月）"), "fieldtype": "Int", "width": 100},
		{"fieldname": "agreement", "label": _("36 協定"), "fieldtype": "Link", "options": "JP Overtime Agreement", "width": 140},
	]
