"""賃金テーブル（等級・号俸）と給与改定の試算（#12）。

等級は HRMS 標準の Employee Grade、各人の等級・号俸・基本給は Salary Structure Assignment（以下 割当）の
jp_grade・jp_wage_step・base に持つ（標準の grade は従業員マスタから入る読み取り専用の欄のため使わない）。改定を確定すると、改定日から有効な割当を新しく作る。
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate

SSA = "Salary Structure Assignment"


def wage_amount(table, grade, step):
	if not (table and grade and step):
		return None
	return frappe.db.get_value("JP Wage Table Step", {"parent": table, "parenttype": "JP Wage Table", "grade": grade, "step": int(step)},
		"amount")


def latest_assignment(employee, on_date):
	rows = frappe.get_all(SSA, filters={"employee": employee, "docstatus": 1, "from_date": ("<=", getdate(on_date))},
		fields=["name", "salary_structure", "jp_grade", "base", "jp_wage_table", "jp_wage_step", "from_date", "company", "currency",
			"payroll_payable_account", "income_tax_slab"],
		order_by="from_date desc, creation desc", limit=1)
	return rows[0] if rows else None


def assignment_history(employee, until):
	return frappe.get_all(SSA, filters={"employee": employee, "docstatus": 1, "from_date": ("<=", getdate(until))},
		fields=["name", "from_date", "jp_grade", "base"], order_by="from_date asc, creation asc")


def validate_assignment(doc, method=None):
	"""割当に賃金テーブルと号俸があれば、基本給をテーブルの金額にする。"""
	if not doc.get("jp_wage_table"):
		return
	if not (doc.get("jp_grade") and doc.get("jp_wage_step")):
		frappe.throw(_("賃金テーブルを使うときは、等級と号俸を入れてください"))
	amount = wage_amount(doc.jp_wage_table, doc.jp_grade, doc.jp_wage_step)
	if amount is None:
		frappe.throw(_("賃金テーブル {0} に、等級 {1} の {2} 号俸がありません").format(doc.jp_wage_table, doc.jp_grade, doc.jp_wage_step))
	doc.base = amount


def validate_table(doc):
	seen = set()
	for r in doc.steps:
		key = (r.grade, int(r.step or 0))
		if int(r.step or 0) < 1:
			frappe.throw(_("行 {0}：号俸は 1 以上にしてください").format(r.idx))
		if flt(r.amount) <= 0:
			frappe.throw(_("行 {0}：金額を入れてください").format(r.idx))
		if key in seen:
			frappe.throw(_("行 {0}：等級 {1} の {2} 号俸が重なっています").format(r.idx, r.grade, r.step))
		seen.add(key)
	doc.steps.sort(key=lambda r: (r.grade, int(r.step)))
	for i, r in enumerate(doc.steps, 1):
		r.idx = i


def generate_steps(doc):
	if not (doc.gen_grade and doc.gen_steps and flt(doc.gen_start) > 0):
		frappe.throw(_("等級・1 号俸の金額・号俸の数を入れてください"))
	doc.steps = [r for r in doc.steps if r.grade != doc.gen_grade]
	for i in range(int(doc.gen_steps)):
		doc.append("steps", {"grade": doc.gen_grade, "step": i + 1, "amount": flt(doc.gen_start) + flt(doc.gen_pitch) * i})
	validate_table(doc)


def collect_employees(doc):
	"""改定日の前日に有効な割当のある在籍者を集め、号俸に昇給号数を足した改定案を作る。"""
	doc.employees = []
	emps = frappe.get_all("Employee", filters={"company": doc.company, "status": "Active", "date_of_joining": ("<", doc.effective_date)},
		pluck="name", order_by="name")
	before = frappe.utils.add_days(doc.effective_date, -1)
	for emp in emps:
		a = latest_assignment(emp, before)
		if not a:
			continue
		row = {"employee": emp, "salary_structure": a.salary_structure, "grade_current": a.jp_grade, "step_current": a.jp_wage_step,
			"base_current": a.base, "grade_new": a.jp_grade, "step_new": (a.jp_wage_step or 0) + int(doc.step_increase or 0) if a.jp_wage_step else None}
		doc.append("employees", row)
	calculate(doc)


def calculate(doc):
	for r in doc.employees:
		if not r.base_current:
			a = latest_assignment(r.employee, frappe.utils.add_days(doc.effective_date, -1))
			if a:
				r.update({"salary_structure": a.salary_structure, "grade_current": a.jp_grade, "step_current": a.jp_wage_step,
					"base_current": a.base})
		amount = wage_amount(doc.wage_table, r.grade_new, r.step_new) if doc.wage_table else None
		if amount is not None:
			r.base_new = amount
		if not r.base_new:
			r.base_new = r.base_current
		r.increase = flt(r.base_new) - flt(r.base_current)
		r.increase_rate = flt(r.increase) / flt(r.base_current) * 100 if flt(r.base_current) else 0
	doc.headcount = len(doc.employees)
	doc.total_current = sum(flt(r.base_current) for r in doc.employees)
	doc.total_new = sum(flt(r.base_new) for r in doc.employees)
	doc.monthly_increase = doc.total_new - doc.total_current
	doc.average_rate = doc.monthly_increase / doc.total_current * 100 if doc.total_current else 0
	doc.annual_cost = round(doc.monthly_increase * (12 + flt(doc.bonus_months)) * (1 + flt(doc.welfare_rate) / 100))


def apply_revision(doc):
	"""改定日から有効な割当を作って確定する。"""
	for r in doc.employees:
		if frappe.db.exists(SSA, {"employee": r.employee, "from_date": doc.effective_date, "docstatus": 1}):
			frappe.throw(_("{0}：改定日 {1} に有効な給与体系の割当がすでにあります").format(r.employee_name or r.employee, doc.effective_date))
		cur = latest_assignment(r.employee, doc.effective_date)
		if not cur:
			frappe.throw(_("{0}：今の給与体系の割当がありません").format(r.employee_name or r.employee))
		ssa = frappe.get_doc({"doctype": SSA, "employee": r.employee, "company": doc.company, "salary_structure": cur.salary_structure,
			"from_date": doc.effective_date, "base": r.base_new, "jp_grade": r.grade_new, "currency": cur.currency,
			"payroll_payable_account": cur.payroll_payable_account, "income_tax_slab": cur.income_tax_slab,
			"jp_wage_table": doc.wage_table if doc.wage_table and r.step_new else None, "jp_wage_step": r.step_new if doc.wage_table else None})
		ssa.flags.ignore_permissions = True
		ssa.insert()
		ssa.submit()
		r.db_set("assignment", ssa.name)


def cancel_revision(doc):
	for r in doc.employees:
		if r.assignment and frappe.db.get_value(SSA, r.assignment, "docstatus") == 1:
			ssa = frappe.get_doc(SSA, r.assignment)
			ssa.flags.ignore_permissions = True
			ssa.cancel()
