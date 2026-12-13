"""退職金規程（ポイント制・勤続年数制）による退職金の計算（#12）。

- 勤続期間：入社日から退職日まで。規程で選べば 1 か月未満の端数を 1 か月に切り上げる
- ポイント制：給与体系の割当（Salary Structure Assignment）の等級の履歴から、期間ごとに
  「1 年あたりのポイント × 月数 ÷ 12」を積み上げる（端数の日は 30 日を 1 か月として按分）。
  最初の割当より前の在籍期間は、最初の割当の等級として数える
- 勤続年数制：退職時の基本給 × 満年数に応じた支給率
- どちらも最後に退職の事由ごとの支給割合を掛け、1 円未満を切り捨てる
- 退職所得の源泉徴収税額・住民税は計算しない
"""

import math

import frappe
from dateutil.relativedelta import relativedelta
from frappe import _
from frappe.utils import add_days, flt, getdate

from japan_hr_compliance.jp_payroll.wage import assignment_history


def num(x):
	"""1,234 / 12.5 の形にする（末尾の .0 は出さない）。"""
	x = round(flt(x), 2)
	return f"{x:,.0f}" if x == int(x) else f"{x:,.2f}".rstrip("0").rstrip(".")


def span(start, end):
	"""start から end（含む）までの (年, 月, 日)。"""
	d = relativedelta(add_days(getdate(end), 1), getdate(start))
	return d.years, d.months, d.days


def service_length(joining, retirement, round_up):
	y, m, d = span(joining, retirement)
	months = y * 12 + m + (1 if round_up and d > 0 else 0)
	return months // 12, months % 12, months


def reason_percent(rule, reason, years):
	rows = [r for r in rule.reason_rates if r.reason == reason and years >= int(r.years)]
	if not rows:
		return 100.0
	return flt(max(rows, key=lambda r: int(r.years)).percent)


def accrue_points(rule, employee, joining, retirement):
	rates = {r.grade: flt(r.points_per_year) for r in rule.point_rates}
	hist = assignment_history(employee, retirement)
	if not hist:
		frappe.throw(_("給与体系の割当がないため、等級の履歴がわかりません"))
	lines, total = [], 0.0
	for i, a in enumerate(hist):
		start = getdate(joining) if i == 0 else max(getdate(a.from_date), getdate(joining))
		end = add_days(hist[i + 1].from_date, -1) if i + 1 < len(hist) else getdate(retirement)
		if getdate(end) < start:
			continue
		if a.jp_grade not in rates:
			frappe.throw(_("退職金規程に、等級 {0} のポイントがありません").format(a.jp_grade or _("（未設定）")))
		y, m, d = span(start, end)
		months = y * 12 + m + d / 30
		pts = round(rates[a.jp_grade] * months / 12, 2)
		total += pts
		lines.append(_("{0} 〜 {1}　等級 {2}　{3} か月 × {4} ÷ 12 ＝ {5} ポイント").format(
			frappe.format(start, {"fieldtype": "Date"}), frappe.format(end, {"fieldtype": "Date"}), a.jp_grade, num(months), num(rates[a.jp_grade]), num(pts)))
	return round(total, 2), lines


def base_at(employee, on_date):
	hist = assignment_history(employee, on_date)
	return flt(hist[-1].base) if hist else 0.0


def calculate(doc):
	rule = frappe.get_doc("JP Retirement Allowance Rule", doc.rule)
	if rule.company != doc.company:
		frappe.throw(_("別の会社の退職金規程は使えません"))
	joining = doc.joining_date or frappe.db.get_value("Employee", doc.employee, "date_of_joining")
	if getdate(doc.retirement_date) < getdate(joining):
		frappe.throw(_("退職日が入社日より前です"))
	years, months, total = service_length(joining, doc.retirement_date, rule.round_up_month)
	doc.service_years, doc.service_months, doc.total_months = years, months, total
	doc.base_at_retirement = base_at(doc.employee, doc.retirement_date)
	doc.points = doc.service_rate = 0
	lines = [_("勤続期間：{0} 〜 {1}（{2} 年 {3} か月）").format(frappe.format(joining, {"fieldtype": "Date"}),
		frappe.format(doc.retirement_date, {"fieldtype": "Date"}), years, months)]
	if years < int(rule.min_years or 0):
		doc.gross_amount = doc.amount = 0
		doc.reason_percent = 0
		lines.append(_("勤続年数が規程の最低年数（{0} 年）に満たないため支給しません").format(rule.min_years))
		doc.detail = "\n".join(lines)
		return
	if rule.method == "ポイント制":
		doc.points, plines = accrue_points(rule, doc.employee, joining, doc.retirement_date)
		lines += plines
		doc.gross_amount = doc.points * flt(rule.point_price)
		lines.append(_("基準額：{0} ポイント × ポイント単価 {1} 円 ＝ {2} 円").format(num(doc.points), num(rule.point_price), num(doc.gross_amount)))
	else:
		rows = [r for r in rule.service_rates if years >= int(r.years)]
		doc.service_rate = flt(max(rows, key=lambda r: int(r.years)).rate) if rows else 0
		doc.gross_amount = doc.base_at_retirement * doc.service_rate
		lines.append(_("基準額：退職時の基本給 {0} 円 × 支給率 {1} か月分（勤続 {2} 年）＝ {3} 円").format(
			num(doc.base_at_retirement), num(doc.service_rate), years, num(doc.gross_amount)))
	doc.reason_percent = reason_percent(rule, doc.reason, years)
	doc.amount = math.floor(flt(doc.gross_amount) * doc.reason_percent / 100 + 1e-9)
	lines.append(_("退職の事由：{0}　支給割合 {1}%　退職金 {2} 円").format(doc.reason, num(doc.reason_percent), num(doc.amount)))
	doc.detail = "\n".join(lines)
