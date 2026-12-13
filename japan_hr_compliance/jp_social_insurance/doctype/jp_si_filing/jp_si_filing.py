"""社会保険の届出データ（JP SI Filing）。

1. 届出の種類と期間を選んで「対象者を集める」：資格の取得・喪失、決定（算定・月変）、賞与の明細から対象者を集め、
   1 人ずつ仕様どおりの行が作れるかを確かめる（作れない人は理由を出す）
2. 「CSV を作成」：SHFD0006.CSV（Shift_JIS）をその場でダウンロードする。ファイルはサーバーに残さない
   （個人番号を含める場合があるため）。個人番号を含めるのは事務取扱担当者だけで、理由の入力と出力のログが残る
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, getdate, now_datetime

from japan_hr_compliance.jp_hr_core.workplace import SCHEME_SOCIAL, get_employee_insurance_unit, get_insurance_unit
from japan_hr_compliance.jp_social_insurance import constants as C
from japan_hr_compliance.jp_social_insurance import employee_data as ed
from japan_hr_compliance.jp_social_insurance.filing import csvspec as cs
from japan_hr_compliance.jp_social_insurance.filing import records as rc

OK = "作成可"
ERROR = "エラー"
DUMMY_MY_NUMBER = "000000000000"  # 確認のときだけ使う（番号は復号しない）


class JPSIFiling(Document):
	def validate(self):
		if self.filing_type == rc.SANTEI:
			if not self.year:
				frappe.throw(_("定時決定の年を入れてください。"))
		elif not (self.from_date and self.to_date) or getdate(self.from_date) > getdate(self.to_date):
			frappe.throw(_("期間を入れてください。"))
		self.ok_count = sum(1 for r in self.rows if r.status == OK)
		self.error_count = sum(1 for r in self.rows if r.status == ERROR)

	# --- 事業所 -------------------------------------------------------------------------------------
	def ref_date(self):
		return getdate(f"{self.year}-07-01") if self.filing_type == rc.SANTEI else getdate(self.to_date)

	def unit(self):
		unit = get_insurance_unit(self.workplace, SCHEME_SOCIAL, self.ref_date())
		if not unit or not unit.office_symbol or not unit.office_no:
			frappe.throw(_("この事業場に「健康保険・厚生年金」の事業所整理記号・事業所番号がありません。"))
		return unit

	def belongs(self, employee, on_date, unit):
		found = get_employee_insurance_unit(employee, SCHEME_SOCIAL, on_date)
		return bool(found and found.applied_workplace == unit.applied_workplace)

	# --- 対象者 -------------------------------------------------------------------------------------
	def candidates(self, unit):
		"""[(employee, 元の記録の種類, [元の記録の name], 基準日, 届出の材料)]"""
		t = self.filing_type
		out = []
		if t in (rc.ACQUISITION, rc.LOSS):
			start, end = getdate(self.from_date), getdate(self.to_date)
			for emp in frappe.get_all("Employee", filters={"company": self.company}, pluck="name"):
				dates = set()
				for ins in (C.INS_HEALTH, C.INS_PENSION):
					for q, cat in ed.get_qualification_periods(emp, ins):
						d = q.acquired if t == rc.ACQUISITION else q.lost
						if d and start <= d <= end:
							dates.add((d, cat))
				for d, cat in sorted(dates)[:1]:
					probe = d if t == rc.ACQUISITION else frappe.utils.add_days(d, -1)
					if self.belongs(emp, probe, unit):
						out.append((emp, "Employee", [emp], d, frappe._dict(category=cat)))
		elif t in (rc.SANTEI, rc.GETSUGAKU):
			filters = {"company": self.company, "docstatus": 1}
			if t == rc.SANTEI:
				filters.update(determination_type="定時決定", year=cint(self.year))
			else:
				filters.update(determination_type="随時改定", applicable=1,
					effective_from=("between", [self.from_date, self.to_date]))
			for name in frappe.get_all("JP Remuneration Determination", filters=filters, pluck="name", order_by="employee"):
				det = frappe.get_doc("JP Remuneration Determination", name)
				on = getdate(f"{det.year}-07-01") if t == rc.SANTEI else getdate(det.effective_from)
				if self.belongs(det.employee, on, unit):
					out.append((det.employee, "JP Remuneration Determination", [name], on, det))
		elif t == rc.BONUS:
			slips = frappe.get_all("Salary Slip", filters={"company": self.company, "docstatus": 1, "jp_is_bonus": 1,
				"jp_bonus_report_required": 1, "posting_date": ("between", [self.from_date, self.to_date])},
				fields=["name", "employee", "posting_date"], order_by="posting_date")
			grouped = defaultdict(list)
			for s in slips:
				grouped[(s.employee, getdate(s.posting_date).strftime("%Y%m"))].append(s)
			for (emp, _month), group in sorted(grouped.items()):
				if self.belongs(emp, group[-1].posting_date, unit):
					payments = [rc.bonus_amounts(s.name) for s in group]
					out.append((emp, "Salary Slip", [s.name for s in group], getdate(group[-1].posting_date), payments))
		return out

	def build_line(self, office, employee, on_date, material, my_numbers=None):
		p = rc.person(employee, my_numbers)
		t = self.filing_type
		if t == rc.ACQUISITION:
			from japan_hr_compliance.jp_hr_core.address import get_address_at

			values = rc.acquisition(office, p, on_date, rc.acquisition_remuneration(employee, on_date),
				has_dependents=rc.has_hi_dependents(employee, on_date),
				short_time=material.category == C.CATEGORY_SHORT_TIME, address=get_address_at(employee, on_date))
		elif t == rc.LOSS:
			died = bool(p.death_date and frappe.utils.add_days(p.death_date, 1) == getdate(on_date))
			values = rc.loss(office, p, on_date, retired_on=p.death_date if died else p.relieving_date, died=died)
		elif t == rc.SANTEI:
			values = rc.santei(office, p, material)
		elif t == rc.GETSUGAKU:
			values = rc.getsugaku(office, p, material)
		else:
			values = rc.bonus(office, p, material)
		return cs.build_record(rc.KINDS[t], values)

	def my_number_names(self, employees):
		return {r.employee: r.name for r in frappe.get_all("JP My Number", filters={"employee": ("in", list(employees)),
			"owner_type": "本人", "status": "有効"}, fields=["name", "employee"])}

	@frappe.whitelist()
	def collect(self):
		"""対象者を集め、1 人ずつ行が作れるかを確かめる。"""
		self.check_permission("write")
		unit = self.unit()
		office = rc.office_values(unit)
		cands = self.candidates(unit)
		numbers = self.my_number_names([c[0] for c in cands]) if cint(self.include_my_number) else {}
		self.rows = []
		for employee, source_doctype, names, on_date, material in cands:
			dummy = {employee: DUMMY_MY_NUMBER} if employee in numbers else {}
			row = {"employee": employee, "source_doctype": source_doctype, "source_name": names[-1],
				"source_names": ", ".join(names) if len(names) > 1 else None}
			try:
				if cint(self.include_my_number) and employee not in numbers:
					raise cs.SpecError(_("個人番号が登録されていません（基礎年金番号を使うときは「個人番号を含める」を外す）。"))
				self.build_line(office, employee, on_date, material, dummy)
				row.update(status=OK, message=None)
			except (cs.SpecError, frappe.ValidationError) as e:
				row.update(status=ERROR, message=str(e))
			self.append("rows", row)
		self.save()
		return {"ok": self.ok_count, "error": self.error_count}

	def next_media_serial(self):
		last = frappe.get_all("JP SI Filing", filters={"workplace": self.workplace, "media_serial": (">", 0)},
			fields=["media_serial"], order_by="created_on desc", limit=1)
		return (int(last[0].media_serial) % 999) + 1 if last else 1

	def render(self, reason_type=None, reason=None):
		"""CSV のバイト列を作る（エラーがあれば作らない）。"""
		unit = self.unit()
		office = rc.office_values(unit)
		cands = self.candidates(unit)
		if not cands:
			frappe.throw(_("対象者がいません。「対象者を集める」を確かめてください。"))
		my_numbers = {}
		if cint(self.include_my_number):
			from japan_hr_compliance.jp_hr_core import my_number

			names = self.my_number_names([c[0] for c in cands])
			decrypted = my_number.get_numbers_for_output(list(names.values()), reason_type, reason,
				f"社会保険の届出データ（{self.filing_type}・{self.name}）")
			my_numbers = {emp: decrypted[n] for emp, n in names.items() if n in decrypted}
		lines, errors = [], []
		for employee, _doctype, _names, on_date, material in cands:
			try:
				lines.append(self.build_line(office, employee, on_date, material, my_numbers))
			except (cs.SpecError, frappe.ValidationError) as e:
				errors.append(f"{employee}：{e}")
		if errors:
			frappe.throw("<br>".join(errors), title=_("作成できない人がいます"))
		serial = self.next_media_serial()
		now = now_datetime()
		content = cs.render_file(rc.media_record(unit, serial, now), rc.office_record(unit), lines)
		self.db_set({"media_serial": serial, "created_on": now, "created_by": frappe.session.user})
		return content


@frappe.whitelist(methods=["POST"])
def download(name, reason_type=None, reason=None):
	"""SHFD0006.CSV をダウンロードさせる。"""
	doc = frappe.get_doc("JP SI Filing", name)
	doc.check_permission("write")
	try:
		content = doc.render(reason_type, reason)
	except cs.SpecError as e:
		frappe.throw(str(e))
	frappe.response.filename = cs.FILE_NAME
	frappe.response.filecontent = content
	frappe.response.type = "download"
