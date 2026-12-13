"""社会保険の届出データ（日本年金機構の CSV 形式届書 第17.0版、年金事務所提出）のテスト。"""

from datetime import date

import frappe

from japan_hr_compliance.jp_social_insurance import constants as C
from japan_hr_compliance.jp_social_insurance.doctype.jp_si_filing import jp_si_filing as api
from japan_hr_compliance.jp_social_insurance.filing import csvspec as cs
from japan_hr_compliance.jp_social_insurance.filing import records as rc
from japan_hr_compliance.tests import fixtures as fx
from japan_hr_compliance.tests import si_fixtures as sf
from japan_hr_compliance.tests.test_si_bonus_labour import bonus_slip
from japan_hr_compliance.tests.test_si_determination import manual, q
from japan_hr_compliance.tests.test_si_monthly import SITestCase

WORKPLACE = "テスト届出事業場"
ADDRESS = {"valid_from": "2020-04-01", "postal_code": "1700013", "prefecture": "東京都", "municipality": "豊島区",
	"lg_code": "131164", "address_line": "東池袋9-9-9（架空）"}

# 仕様書の作成例（第4章）。様式コードから最後の項目まで
SAMPLES = {
	"acquisition": "2200700,21,01,ｹｲﾄ,123,,ｺｳﾈﾝ ｲﾁﾛｳ,厚年　一郎,5,560809,1,1,123456789000,,,,,9,010501,0,198000,0,198000,,,,,,,,,,,,",
	"bonus": "2265700,21,57,ｹﾏ,1,ｹﾝﾎﾟ ｲﾁﾛｳ,健保　一郎,5,210527,9,010725,600000,0,600000,,,,,,,",
	"santei": "2225700,21,57,ｹﾏ,1,ｹﾝﾎﾟ ｲﾁﾛｳ,健保　一郎,5,210527,9,01,09,0300,0300,9,30,09,,,,,04,05,06,31,30,31,300000,"
		"300000,300000,0,0,0,300000,300000,300000,900000,300000,0,,,,,,,,,,,,,,",
}


def ensure_filing_workplace():
	if not frappe.db.exists("JP Workplace", WORKPLACE):
		_create_filing_workplace()
	frappe.db.set_value("JP Workplace", WORKPLACE, "jp_si_prefecture", "東京都")


def _create_filing_workplace():
	fx.ensure_workplace(WORKPLACE, branch="テスト届出支店", units=[{
		"scheme": "健康保険・厚生年金", "office_symbol": "01-ケイト", "office_no": "123", "valid_from": "2000-01-01",
		"office_name": "テスト人事Ａ株式会社", "owner_name": "架空 太郎",
		"office_postal_code": "170-0013", "office_address": "東京都豊島区東池袋９－９－９", "office_phone": "03-1234-5678"}])


def insured(joining="2026-04-01", **kw):
	ensure_filing_workplace()
	emp = sf.make_employee(joining=joining, contract={"workplace": WORKPLACE}, jp_last_name_kana="シケン",
		jp_first_name_kana="ハナコ", gender="Female", jp_basic_pension_no="1234-567890", jp_si_insured_no="17",
		jp_addresses=[ADDRESS], **kw)
	return emp


def filing(filing_type, **kw):
	return frappe.get_doc({"doctype": "JP SI Filing", "company": fx.COMPANY, "workplace": WORKPLACE,
		"filing_type": filing_type, **kw}).insert(ignore_permissions=True)


def rows_of(doc, employee):
	return [r for r in doc.rows if r.employee == employee]


class TestCsvSpec(SITestCase):
	def test_document_samples_pass(self):
		"""仕様書の作成例の 1 行を、そのまま組み立て直せる。"""
		for kind, line in SAMPLES.items():
			values = line.split(",")
			fields = cs.layout()[kind]["fields"]
			self.assertEqual(len(values), len(fields), kind)
			self.assertEqual(cs.build_record(kind, {f["no"]: v for f, v in zip(fields, values)}), line)

	def test_characters_and_dates(self):
		self.assertEqual(cs.half_kana("コウネン　イチロウ"), "ｺｳﾈﾝ ｲﾁﾛｳ")
		self.assertEqual(cs.half_kana("がっこう"), "ｶﾞｯｺｳ")
		self.assertEqual(cs.full_width("厚年 一郎"), "厚年　一郎")
		self.assertEqual(cs.split_office_symbol("01－ケイト"), ("01", "ｹｲﾄ"))
		self.assertEqual(cs.wareki(date(2019, 5, 1)), ("9", "010501"))
		self.assertEqual(cs.wareki(date(2019, 4, 30)), ("7", "310430"))
		self.assertEqual(cs.wareki(date(1981, 8, 9)), ("5", "560809"))
		self.assertEqual(cs.thousand_yen(300000), "0300")
		self.assertFalse(cs.is_kanji_text("髙"))  # JIS 第一・第二水準にない字
		self.assertFalse(cs.is_one_byte_text("ABC."))
		with self.assertRaises(cs.SpecError):
			cs.check_field({"no": 7, "name": "氏名（カナ）", "attr": "カナ", "length": "1～25"}, "")

	def test_file_structure(self):
		content = cs.render_file({1: "21", 2: "01", 3: "ｹｲﾄ", 4: "001", 5: "20261213", 6: "22223"},
			{1: "21", 2: "01", 3: "ｹｲﾄ", 4: "123", 5: "170", 6: "0013", 7: "東京都豊島区東池袋９－９－９", 8: "テスト株式会社",
			9: "架空　太郎", 10: "03", 11: "1234", 12: "5678"}, [SAMPLES["bonus"]])
		text = content.decode("shift_jis")
		self.assertEqual(text.split("\r\n")[:5], ["21,01,ｹｲﾄ,001,20261213,22223", "[kanri]", ",001",
			"21,01,ｹｲﾄ,123,170,0013,東京都豊島区東池袋９−９−９,テスト株式会社,架空　太郎,03,1234,5678", "[data]"])
		self.assertTrue(text.endswith(SAMPLES["bonus"] + "\r\n"))
		self.assertIn(b"\x81|", content)  # 全角ハイフンは Shift_JIS の 817C


class TestFilingData(SITestCase):
	def test_acquisition(self):
		emp = insured(joining="2026-04-01")
		hist = frappe.get_all("JP Standard Remuneration History", filters={"employee": emp.name}, pluck="name")[0]
		frappe.db.set_value("JP Standard Remuneration History", hist, "remuneration", 205000)
		doc = filing(rc.ACQUISITION, from_date="2026-04-01", to_date="2026-04-30")
		doc.collect()
		row = rows_of(doc, emp.name)[0]
		self.assertEqual(row.status, api.OK, row.message)
		line = doc.build_line(rc.office_values(doc.unit()), emp.name, date(2026, 4, 1), frappe._dict(category=C.CATEGORY_GENERAL))
		v = line.split(",")
		self.assertEqual(v[:5], ["2200700", "21", "01", "ｹｲﾄ", "123"])
		self.assertEqual(v[6], "ｼｹﾝ ﾊﾅｺ")
		self.assertEqual((v[8], v[9], v[10], v[11]), ("5", "560510", "2", "1"))  # 昭和56年5月10日・女子・取得区分1
		self.assertEqual((v[12], v[15], v[16]), ("", "1234", "567890"))  # 個人番号なし → 基礎年金番号
		self.assertEqual((v[17], v[18], v[19]), ("9", "080401", "0"))  # 令和8年4月1日・被扶養者なし
		self.assertEqual((v[20], v[21], v[22]), ("205000", "0", "205000"))
		self.assertEqual((v[29], v[30], v[32]), ("170", "0013", "東京都豊島区東池袋９−９−９（架空）".replace("−", "－")))

		content = doc.render()
		self.assertTrue(content.decode("shift_jis").startswith("21,01,ｹｲﾄ,"))
		doc.reload()
		first = doc.media_serial
		doc.render()
		doc.reload()
		self.assertEqual(doc.media_serial, first % 999 + 1)  # 媒体通番は作るたびに進む

	def test_missing_data_is_reported(self):
		emp = insured(joining="2026-05-01")
		hist = frappe.get_all("JP Standard Remuneration History", filters={"employee": emp.name}, pluck="name")[0]
		frappe.db.set_value("JP Standard Remuneration History", hist, "remuneration", 205000)
		frappe.db.set_value("Employee", emp.name, "jp_basic_pension_no", None)
		doc = filing(rc.ACQUISITION, from_date="2026-05-01", to_date="2026-05-31")
		doc.collect()
		row = rows_of(doc, emp.name)[0]
		self.assertEqual(row.status, api.ERROR)
		self.assertIn("個人番号も基礎年金番号もありません", row.message)
		with self.assertRaises(frappe.ValidationError):
			doc.render()

	def test_loss(self):
		emp = insured(joining="2025-04-01")
		sf.set_relieving(emp.name, "2026-06-30")
		doc = filing(rc.LOSS, from_date="2026-07-01", to_date="2026-07-31")
		doc.collect()
		row = rows_of(doc, emp.name)[0]
		self.assertEqual(row.status, api.OK, row.message)
		v = doc.build_line(rc.office_values(doc.unit()), emp.name, date(2026, 7, 1), None).split(",")
		self.assertEqual((v[0], v[5]), ("2201700", "17"))
		self.assertEqual((v[13], v[14], v[15], v[16], v[17]), ("9", "080701", "4", "9", "080630"))  # 喪失日・退職等・退職日

	def test_santei(self):
		emp = insured(joining="2025-04-01")
		det = manual(emp.name, "定時決定", q([(30, 300000), (31, 300000), (30, 300000)]), year=2026)
		det.submit()
		doc = filing(rc.SANTEI, year=2026)
		doc.collect()
		row = rows_of(doc, emp.name)[0]
		self.assertEqual(row.status, api.OK, row.message)
		v = doc.build_line(rc.office_values(doc.unit()), emp.name, date(2026, 7, 1), frappe.get_doc(
			"JP Remuneration Determination", det.name)).split(",")
		self.assertEqual((v[0], v[9], v[10], v[11]), ("2225700", "9", "08", "09"))
		self.assertEqual((v[12], v[13]), ("0170", "0170"))  # 従前の標準報酬月額（千円）
		self.assertEqual(v[21:24], ["04", "05", "06"])
		self.assertEqual(v[24:27], ["30", "31", "30"])
		self.assertEqual((v[36], v[37]), ("900000", "300000"))

	def test_getsugaku(self):
		emp = insured(joining="2025-04-01", base=300000, health=300000)
		for m in ("2026-01-01", "2026-02-01", "2026-03-01"):
			sf.make_slip(emp.name, m, submit=True)
		ssa = frappe.get_doc({"doctype": "Salary Structure Assignment", "employee": emp.name,
			"salary_structure": sf.STRUCTURE, "company": fx.COMPANY, "from_date": "2026-04-01", "base": 400000,
			"currency": "JPY", "payroll_payable_account": frappe.db.get_value("Company", fx.COMPANY,
				"default_payroll_payable_account")})
		ssa.insert(ignore_permissions=True)
		ssa.submit()
		for m in ("2026-04-01", "2026-05-01", "2026-06-01"):
			sf.make_slip(emp.name, m, submit=True)
		from japan_hr_compliance.jp_social_insurance import determination as det

		det.extract_occasional_candidates(fx.COMPANY, "2026-06-01")
		name = frappe.db.get_value("JP Remuneration Determination", {"employee": emp.name, "determination_type": "随時改定"})
		frappe.get_doc("JP Remuneration Determination", name).submit()
		doc = filing(rc.GETSUGAKU, from_date="2026-07-01", to_date="2026-07-31")
		doc.collect()
		row = rows_of(doc, emp.name)[0]
		self.assertEqual(row.status, api.OK, row.message)
		v = doc.build_line(rc.office_values(doc.unit()), emp.name, date(2026, 7, 1), frappe.get_doc(
			"JP Remuneration Determination", name)).split(",")
		self.assertEqual((v[0], v[9], v[10], v[11]), ("2221700", "9", "08", "07"))  # 令和8年7月改定
		self.assertEqual((v[12], v[13]), ("0300", "0300"))
		self.assertEqual((v[17], v[18]), ("04", "1"))  # 4月に昇給
		self.assertEqual(v[21:24], ["04", "05", "06"])
		self.assertEqual(v[45], "固定的賃金の変動（増額）")

	def test_bonus_same_month_is_combined(self):
		emp = insured(joining="2025-04-01")
		bonus_slip(emp.name, "2026-07-05", 200000, submit=True)
		bonus_slip(emp.name, "2026-07-25", 400870, submit=True)
		doc = filing(rc.BONUS, from_date="2026-07-01", to_date="2026-07-31")
		doc.collect()
		rows = rows_of(doc, emp.name)
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0].status, api.OK, rows[0].message)
		slips = frappe.get_all("Salary Slip", filters={"employee": emp.name, "jp_is_bonus": 1, "docstatus": 1}, pluck="name")
		payments = [rc.bonus_amounts(s) for s in slips]
		v = doc.build_line(rc.office_values(doc.unit()), emp.name, date(2026, 7, 25), payments).split(",")
		self.assertEqual((v[0], v[9], v[10]), ("2265700", "9", "080725"))
		self.assertEqual((v[11], v[12], v[13]), ("600870", "0", "600000"))  # 合計は 1,000 円未満切捨て
		self.assertEqual(v[19], "05")  # 同じ月の合算：初回の支払日

	def test_my_number_only_for_officer(self):
		emp = insured(joining="2026-06-01")
		doc = filing(rc.ACQUISITION, from_date="2026-06-01", to_date="2026-06-30", include_my_number=1)
		doc.collect()
		self.assertIn("個人番号が登録されていません", rows_of(doc, emp.name)[0].message)
		with self.assertRaises(frappe.PermissionError):
			doc.render("届出書の作成（社会保険）", "資格取得届の作成")
