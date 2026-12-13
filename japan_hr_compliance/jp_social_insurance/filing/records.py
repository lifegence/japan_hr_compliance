"""社会保険の届出データ（年金事務所提出の CSV）のレコードを、社員・決定・賞与の記録から作る。

対象の届出：資格取得届・資格喪失届・算定基礎届・月額変更届・賞与支払届（いずれも 70 歳以上被用者の届を兼ねる）。
各関数は {項番: 値} を返す。値の文字・桁の検査は csvspec.build_record が行う。

自動で決めないもの（社員ごとに届出の前に確認する）
- 坑内員・厚生年金基金の加入員の種別、二以上事業所勤務者、退職後の継続再雇用者、特定減額特例対象者などの備考欄の項目
- 住所のカナ（個人番号を設定しない社員の資格取得届では、住所は漢字だけを設定する）
"""

import re

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, flt, getdate

from japan_hr_compliance.jp_social_insurance import constants as C
from japan_hr_compliance.jp_social_insurance import employee_data as ed
from japan_hr_compliance.jp_social_insurance.filing import csvspec as cs

ACQUISITION = "資格取得届"
LOSS = "資格喪失届"
SANTEI = "算定基礎届"
GETSUGAKU = "月額変更届"
BONUS = "賞与支払届"
KINDS = {ACQUISITION: "acquisition", LOSS: "loss", SANTEI: "santei", GETSUGAKU: "getsugaku", BONUS: "bonus"}

AGE_70 = 70


class Office(frappe._dict):
	"""事業所（JP Workplace の「健康保険・厚生年金」の適用の行）。"""


def office_values(unit):
	"""事業所整理記号・事業所番号から、各レコードの先頭の項目（都道府県コード・郡市区符号・事業所記号・事業所番号）。"""
	prefecture = frappe.db.get_value("JP Workplace", unit.applied_workplace or unit.parent, "jp_si_prefecture")
	if not prefecture:
		raise cs.SpecError(_("事業場に「社会保険の都道府県」が登録されていません。"))
	pref = cs.PREFECTURE_CODES.get(prefecture)
	if not pref:
		raise cs.SpecError(_("都道府県の名前が違います（{0}）。").format(prefecture))
	city, symbol = cs.split_office_symbol(unit.office_symbol)
	return pref, city, symbol, re.sub(r"\D", "", unit.office_no or "")


def media_record(unit, serial, created_on):
	pref, city, symbol, _no = office_values(unit)
	return {1: pref, 2: city, 3: symbol, 4: f"{int(serial):03d}", 5: getdate(created_on).strftime("%Y%m%d"),
		6: cs.REPRESENTATIVE_FORM_CODE}


def office_record(unit):
	pref, city, symbol, no = office_values(unit)
	postal1, postal2 = cs.split_postal(unit.office_postal_code)
	tel = cs.split_phone(unit.office_phone)
	return {1: pref, 2: city, 3: symbol, 4: no, 5: postal1, 6: postal2, 7: cs.full_width(unit.office_address),
		8: cs.full_width(unit.office_name), 9: cs.full_width(unit.owner_name), 10: tel[0], 11: tel[1], 12: tel[2]}


# --- 社員 ----------------------------------------------------------------------------------------------
def person(employee, my_numbers=None):
	"""氏名・生年月日・番号など、どの届にも出る社員の項目。"""
	emp = frappe.db.get_value("Employee", employee, ["name", "first_name", "last_name", "jp_last_name_kana",
		"jp_first_name_kana", "date_of_birth", "gender", "jp_basic_pension_no", "jp_si_insured_no", "jp_death_date",
		"relieving_date"], as_dict=True)
	if not (emp.jp_last_name_kana and emp.jp_first_name_kana):
		raise cs.SpecError(_("氏名カナが登録されていません。"))
	if not emp.date_of_birth:
		raise cs.SpecError(_("生年月日が登録されていません。"))
	kanji = cs.full_width(f"{emp.last_name or ''} {emp.first_name or ''}")
	if len(kanji) > 12 or not cs.is_kanji_text(kanji):
		kanji = ""  # 仕様：使えない文字を含む・12 文字を超える場合は省略する
	pension = cs.split_pension_no(emp.jp_basic_pension_no)
	birth = cs.wareki(getdate(emp.date_of_birth))
	return frappe._dict(employee=emp.name, kana=cs.half_kana(f"{emp.jp_last_name_kana} {emp.jp_first_name_kana}"),
		kanji=kanji, birth=birth, birth_date=getdate(emp.date_of_birth), gender=emp.gender, pension=pension,
		insured_no=(emp.jp_si_insured_no or "").strip(), my_number=(my_numbers or {}).get(emp.name, ""),
		death_date=emp.jp_death_date, relieving_date=emp.relieving_date)


def age_on(p, date):
	d = getdate(date)
	return d.year - p.birth_date.year - ((d.month, d.day) < (p.birth_date.month, p.birth_date.day))


def _id_fields(p, required):
	"""(個人番号, 課所符号, 一連番号)。個人番号があれば基礎年金番号は省略する。"""
	if p.my_number:
		return p.my_number, "", ""
	if required and not p.pension[0]:
		raise cs.SpecError(_("個人番号も基礎年金番号もありません。どちらかが必要です。"))
	return "", p.pension[0], p.pension[1]


def _require_insured_no(p):
	if not p.insured_no:
		raise cs.SpecError(_("被保険者整理番号が登録されていません（資格取得の確認通知書に記載の番号）。"))


def _head(office, p):
	"""(様式コードの次の 3 項目, 事業所番号)。office は office_values の戻り値。"""
	pref, city, symbol, no = office
	return {2: pref, 3: city, 4: symbol}, no


def _gender_code(p):
	if p.gender == "Male":
		return "1"
	if p.gender == "Female":
		return "2"
	raise cs.SpecError(_("性別が男・女のどちらでもないため、種別を決められません。"))


def _category(employee, date):
	found = ed.qualification_on(employee, C.INS_PENSION, date) or ed.qualification_on(employee, C.INS_HEALTH, date)
	return found[1] if found else C.CATEGORY_GENERAL


def _schemes(employee, date):
	"""(健康保険に入っている, 厚生年金に入っている)。"""
	return bool(ed.qualification_on(employee, C.INS_HEALTH, date)), bool(ed.qualification_on(employee, C.INS_PENSION, date))


# --- 資格取得届 ------------------------------------------------------------------------------------------
def acquisition(office, p, acquired, remuneration, in_kind=0, has_dependents=False, short_time=False, address=None):
	values, no = _head(office, p)
	values.update({5: no, 6: "", 7: p.kana, 8: p.kanji, 9: p.birth[0], 10: p.birth[1], 11: _gender_code(p), 12: "1"})
	if p.my_number:
		values[13] = p.my_number
	else:
		if not p.pension[0]:
			raise cs.SpecError(_("個人番号も基礎年金番号もありません。どちらかが必要です。"))
		values[16], values[17] = p.pension
		if not address:
			raise cs.SpecError(_("個人番号を設定しないため住所が必要ですが、住所が登録されていません。"))
		values[30], values[31] = cs.split_postal(address.postal_code)
		values[33] = cs.full_width(f"{address.prefecture or ''}{address.municipality or ''}{address.address_line or ''}"
			f"{address.building or ''}")
	values[18], values[19] = cs.wareki(getdate(acquired))
	values[20] = "1" if has_dependents else "0"
	cash, kind = int(flt(remuneration)) - int(flt(in_kind)), int(flt(in_kind))
	values.update({21: cs.yen(cash), 22: cs.yen(kind), 23: cs.yen(cash + kind)})
	if age_on(p, acquired) >= AGE_70:
		values[24] = "1"
	if short_time:
		values[26] = "1"
	return values


# --- 資格喪失届 ------------------------------------------------------------------------------------------
def loss(office, p, lost, retired_on=None, died=False):
	_require_insured_no(p)
	values, no = _head(office, p)
	values.update({5: no, 6: p.insured_no, 7: p.kana, 8: p.kanji, 9: p.birth[0], 10: p.birth[1]})
	values[11], values[12], values[13] = _id_fields(p, required=True)
	values[14], values[15] = cs.wareki(getdate(lost))
	values[16] = "5" if died else "4"
	retired_on = getdate(retired_on or add_days(lost, -1))
	values[17], values[18] = cs.wareki(retired_on)
	if age_on(p, retired_on) >= AGE_70:
		values[24] = "1"
		values[25], values[26] = cs.wareki(retired_on)
	return values


# --- 算定基礎届・月額変更届の共通 ------------------------------------------------------------------------
def _previous_revision(employee, before):
	"""今の標準報酬月額を決めた（改定した）年月。"""
	rows = frappe.get_all("JP Standard Remuneration History", filters={"employee": employee, "docstatus": 1,
		"effective_from": ("<", getdate(before))}, fields=["effective_from"], order_by="effective_from desc", limit=1)
	if not rows:
		raise cs.SpecError(_("従前の標準報酬月額の履歴がありません。"))
	return getdate(rows[0].effective_from)


def _months_block(months):
	"""3 か月分の (支給月, 基礎日数, 通貨, 現物, 合計)、総計、遡及支払の月と額。"""
	rows = sorted(months, key=lambda r: getdate(r.pay_month))
	if len(rows) != 3:
		raise cs.SpecError(_("報酬の月が 3 か月分ありません（{0} か月）。").format(len(rows)))
	out = {"month": [], "days": [], "cash": [], "kind": [], "total": []}
	total_included = 0
	retro_month, retro_amount = "", ""
	for r in rows:
		cash, kind = int(flt(r.cash)), int(flt(r.in_kind))
		out["month"].append(f"{getdate(r.pay_month).month:02d}")
		out["days"].append(f"{min(int(flt(r.base_days)), 31):02d}")
		out["cash"].append(cs.yen(cash))
		out["kind"].append(cs.yen(kind))
		out["total"].append(cs.yen(cash + kind))
		if cint(r.included):
			total_included += cash + kind
		if flt(r.retroactive_pay) and not retro_month:
			retro_month, retro_amount = f"{getdate(r.pay_month).month:02d}", cs.yen(r.retroactive_pay)
	return out, total_included, retro_month, retro_amount


def _remuneration_common(values, det, p, apply_month):
	health, pension = _schemes(det.employee, apply_month)
	values[13] = cs.thousand_yen(det.current_health_standard) if health else ""
	values[14] = cs.thousand_yen(det.current_pension_standard) if pension else ""
	prev = _previous_revision(det.employee, apply_month)
	values[15], values[16] = cs.wareki_year(prev)
	values[17] = f"{prev.month:02d}"
	block, total, retro_month, retro_amount = _months_block(det.months)
	values[20], values[21] = retro_month, retro_amount
	for i in range(3):
		values[22 + i] = block["month"][i]
		values[25 + i] = block["days"][i]
		values[28 + i] = block["cash"][i]
		values[31 + i] = block["kind"][i]
		values[34 + i] = block["total"][i]
	values[37] = cs.yen(total)
	values[38] = cs.yen(det.average)
	adjusted = int(flt(det.adjusted_average))
	values[39] = cs.yen(adjusted) if adjusted and adjusted != int(flt(det.average)) else ""
	if age_on(p, apply_month) >= AGE_70:
		values[40], values[41], values[42] = _id_fields(p, required=True)
		values[43] = "1"


def santei(office, p, det):
	"""算定基礎届（定時決定）。det は JP Remuneration Determination。"""
	_require_insured_no(p)
	apply_month = getdate(f"{det.year}-09-01")
	values, no = _head(office, p)
	values.update({5: p.insured_no, 6: p.kana, 7: p.kanji, 8: p.birth[0], 9: p.birth[1]})
	values[10], values[11] = cs.wareki_year(apply_month)
	values[12] = "09"
	_remuneration_common(values, det, p, apply_month)
	if _category(det.employee, apply_month) == C.CATEGORY_SHORT_TIME:
		values[49] = "1"
	if det.days_category and "パート" in det.days_category:
		values[50] = "1"
	return values


def getsugaku(office, p, det):
	"""月額変更届（随時改定）。"""
	_require_insured_no(p)
	apply_month = getdate(det.effective_from)
	values, no = _head(office, p)
	values.update({5: p.insured_no, 6: p.kana, 7: p.kanji, 8: p.birth[0], 9: p.birth[1]})
	values[10], values[11] = cs.wareki_year(apply_month)
	values[12] = f"{apply_month.month:02d}"
	if det.change_month:
		values[18] = f"{getdate(det.change_month).month:02d}"
	values[19] = {"増額": "1", "減額": "2"}.get(det.direction or "", "")
	_remuneration_common(values, det, p, apply_month)
	if _category(det.employee, apply_month) == C.CATEGORY_SHORT_TIME:
		values[45] = "1"
	values[46] = "固定的賃金の変動（{0}）".format(det.direction) if det.direction else "固定的賃金の変動"
	return values


# --- 賞与支払届 ------------------------------------------------------------------------------------------
def bonus_amounts(slip_name):
	"""賞与の明細の (支払日, 通貨, 現物)。賞与区分の支給項目（保険料の計算と同じ判定）だけを数える。"""
	from japan_hr_compliance.jp_social_insurance import premium

	slip = frappe.get_doc("Salary Slip", slip_name)
	meta = premium.component_meta(r.salary_component for r in slip.earnings)
	cash = kind = 0
	for row in slip.earnings:
		m = meta.get(row.salary_component)
		if premium.is_bonus_component(m):
			if cint(m.jp_in_kind):
				kind += int(flt(row.amount))
			else:
				cash += int(flt(row.amount))
	return frappe._dict(posting_date=getdate(slip.posting_date), cash=cash, kind=kind)


def bonus(office, p, payments):
	"""賞与支払届。payments は bonus_amounts の列。同じ月に 2 回以上支払ったときは合算し、初回の支払日を備考に入れる。"""
	_require_insured_no(p)
	payments = sorted(payments, key=lambda s: s.posting_date)
	paid_on = payments[-1].posting_date
	cash = sum(s.cash for s in payments)
	kind = sum(s.kind for s in payments)
	values, no = _head(office, p)
	values.update({5: p.insured_no, 6: p.kana, 7: p.kanji, 8: p.birth[0], 9: p.birth[1]})
	values[10], values[11] = cs.wareki(paid_on)
	values.update({12: cs.yen(cash), 13: cs.yen(kind), 14: cs.yen((cash + kind) // 1000 * 1000)})
	if age_on(p, paid_on) >= AGE_70:
		values[15], values[16], values[17] = _id_fields(p, required=True)
		values[18] = "1"
	if len(payments) > 1:
		values[20] = f"{payments[0].posting_date.day:02d}"
	return values


def has_hi_dependents(employee, on_date):
	d = getdate(on_date)
	for r in frappe.get_all("JP Employee Dependent", filters={"parent": employee, "parenttype": "Employee"},
			fields=["hi_dependent_from", "hi_dependent_to"]):
		if r.hi_dependent_from and getdate(r.hi_dependent_from) <= d and not (r.hi_dependent_to and getdate(r.hi_dependent_to) < d):
			return True
	return False


def acquisition_remuneration(employee, acquired):
	"""資格取得時の報酬月額（資格取得時決定の履歴）。"""
	rows = frappe.get_all("JP Standard Remuneration History", filters={"employee": employee, "docstatus": 1,
		"decision_type": C.DECISION_ACQUISITION, "effective_from": ("<=", add_months(getdate(acquired), 1))},
		fields=["remuneration", "effective_from"], order_by="effective_from desc", limit=1)
	if not rows or not flt(rows[0].remuneration):
		raise cs.SpecError(_("資格取得時の報酬月額（標準報酬月額の履歴の「資格取得時」）がありません。"))
	return flt(rows[0].remuneration)
