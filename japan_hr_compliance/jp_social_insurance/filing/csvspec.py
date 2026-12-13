"""日本年金機構の CSV 形式届書（電子申請）の文字・桁の規則と、レコードの組み立て。

仕様：日本年金機構「CSV形式届書作成仕様書（電子申請）／電子媒体届書作成仕様書」第17.0版（令和8年10月）。
項目の並び・種別・文字数は nenkin_layout_v17.json（同仕様書の第4章の表を写したもの）に持つ。

- ファイル名は SHFD0006.CSV（年金事務所提出）。媒体管理レコード、"[kanri]"、事業所数情報、事業所情報、"[data]"、
  届書のデータレコードの順。各レコードの終わりは CRLF。項目区切りはカンマで、値にカンマは使えない（引用符の規則はない）
- 1 バイト文字は JIS X 0201（スペース・ハイフン・数字・英字・半角カナ）。2 バイト文字は Shift_JIS の
  JIS X 0208 第一・第二水準（罫線・機種依存文字・外字は不可）
- 文字数は 2 バイト項目は文字数、1 バイト項目はバイト数（濁点・半濁点も 1 文字）で数える
"""

import json
import os
import re
import unicodedata
from functools import lru_cache

FILE_NAME = "SHFD0006.CSV"
OFFICE_MARKER = "[kanri]"
DATA_MARKER = "[data]"
CRLF = "\r\n"
REPRESENTATIVE_FORM_CODE = "22223"

ERA_CODES = (("令和", 9, (2019, 5, 1)), ("平成", 7, (1989, 1, 8)), ("昭和", 5, (1926, 12, 25)), ("大正", 3, (1912, 7, 30)),
	("明治", 1, (1868, 1, 25)))

# 参考資料３ 都道府県コード一覧（事業所整理記号の都道府県。一般の都道府県コードとは異なる）
PREFECTURE_CODES = {
	"北海道": "01", "青森県": "02", "岩手県": "03", "宮城県": "04", "秋田県": "05", "山形県": "06", "福島県": "07", "茨城県": "08",
	"栃木県": "09", "群馬県": "10", "埼玉県": "11", "千葉県": "12", "東京都": "21", "神奈川県": "31", "新潟県": "32", "富山県": "33",
	"石川県": "34", "福井県": "35", "山梨県": "36", "長野県": "37", "岐阜県": "38", "静岡県": "39", "大阪府": "41", "兵庫県": "42",
	"愛知県": "51", "三重県": "52", "滋賀県": "53", "京都府": "54", "奈良県": "55", "和歌山県": "56", "鳥取県": "57", "島根県": "58",
	"岡山県": "59", "広島県": "60", "山口県": "61", "徳島県": "71", "香川県": "72", "愛媛県": "73", "高知県": "74", "福岡県": "75",
	"佐賀県": "76", "長崎県": "77", "熊本県": "78", "大分県": "79", "宮崎県": "80", "鹿児島県": "81", "沖縄県": "82",
}

_ONE_BYTE = re.compile(r"^[ \-0-9A-Za-zｦ-ｯｰ-ﾟ]*$")
_DIGITS = re.compile(r"^[0-9]*$")


class SpecError(ValueError):
	"""項目の値が仕様に合わない。"""


@lru_cache(maxsize=1)
def layout():
	with open(os.path.join(os.path.dirname(__file__), "nenkin_layout_v17.json"), encoding="utf-8") as f:
		return json.load(f)["records"]


# --- 文字の変換 ---------------------------------------------------------------------------------
_HALF = {}
for _cp in range(0xFF66, 0xFF9E):
	_HALF.setdefault(unicodedata.normalize("NFKC", chr(_cp)), chr(_cp))
_HALF["゙"] = "ﾞ"
_HALF["゚"] = "ﾟ"
_HALF["ー"] = "ｰ"
_HALF["－"] = "-"
_HALF["‐"] = "-"
_HALF["−"] = "-"


def half_kana(value):
	"""カナ・ひらがな・英数字を、仕様の 1 バイト文字（半角カナ・英数字・スペース・ハイフン）にする。"""
	if not value:
		return ""
	s = unicodedata.normalize("NFKC", str(value))
	s = "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in s)  # ひらがな → カタカナ
	s = unicodedata.normalize("NFD", s)
	s = "".join(_HALF.get(c, c) for c in s)
	s = re.sub(r"[ 　]+", " ", s).strip()
	return s


def full_width(value):
	"""漢字項目の値を全角にそろえる（英数字・記号・スペースを全角にする）。"""
	if not value:
		return ""
	s = unicodedata.normalize("NFKC", str(value))
	out = []
	for c in s:
		if c == " ":
			out.append("　")
		elif "!" <= c <= "~":
			out.append(chr(ord(c) + 0xFEE0))
		else:
			out.append(c)
	return re.sub("　+", "　", "".join(out)).strip("　")


# Windows で入力される全角記号と、Shift_JIS（JIS X 0208）の対応する文字の違いを吸収する
_SJIS_FIX = str.maketrans({"－": "−", "～": "〜", "￠": "¢", "￡": "£", "￢": "¬", "∥": "‖"})


def to_sjis_text(value):
	return (value or "").translate(_SJIS_FIX)


def _sjis_ok(c):
	"""2 バイト文字が使用可能コード範囲（表３．４－３）にあるか。"""
	try:
		b = to_sjis_text(c).encode("shift_jis")
	except UnicodeEncodeError:
		return False
	if len(b) != 2:
		return False
	code = int.from_bytes(b, "big")
	if code & 0xFF == 0x7F:
		return False
	if 0x849F <= code <= 0x84BE:  # 罫線素辺
		return False
	return (0x8140 <= code <= 0x84BE) or (0x889F <= code <= 0x9872) or (0x989F <= code <= 0xEAA4)


def is_kanji_text(value):
	return all(_sjis_ok(c) for c in value)


def is_one_byte_text(value):
	return bool(_ONE_BYTE.match(value))


# --- 日付 --------------------------------------------------------------------------------------
def wareki(date):
	"""(元号コード, "YYMMDD")。"""
	if not date:
		return "", ""
	for _name, code, start in ERA_CODES:
		if (date.year, date.month, date.day) >= start:
			return str(code), f"{date.year - start[0] + 1:02d}{date.month:02d}{date.day:02d}"
	raise SpecError(f"明治より前の日付は設定できません（{date}）")


def wareki_year(date):
	code, ymd = wareki(date)
	return code, ymd[:2]


# --- 桁・種別の検査 ---------------------------------------------------------------------------------
def _allowed_lengths(spec):
	"""「0～7」「0，2，4」「1」などを (最小, 最大, 許す長さの集合 or None) にする。"""
	spec = spec.replace(",", "，").strip()
	if "～" in spec and "，" not in spec:
		lo, hi = spec.split("～")
		return int(lo), int(hi), None
	values = set()
	for part in spec.split("，"):
		if "～" in part:
			lo, hi = part.split("～")
			values.update(range(int(lo), int(hi) + 1))
		else:
			values.add(int(part))
	return min(values), max(values), values


def _length_ok(value, spec):
	lo, hi, allowed = _allowed_lengths(spec)
	n = len(value)
	return n in allowed if allowed is not None else lo <= n <= hi


def check_field(field, value):
	"""値を検査し、仕様どおりの文字列にして返す。合わなければ SpecError。"""
	value = "" if value is None else str(value)
	attr, length = field["attr"], field["length"]
	label = f"{field['no']} {field['name']}"
	if attr == "－":
		if value:
			raise SpecError(f"{label}：省略する項目です")
		return ""
	if "|" in attr:  # 「漢字 | カナ」など：漢字の文字数で収まらなければカナ
		kanji_len, kana_len = (s.strip() for s in length.split("|"))
		if not value:
			if _length_ok("", kanji_len):
				return ""
			raise SpecError(f"{label}：必須です")
		if is_kanji_text(value) and _length_ok(value, kanji_len):
			return value
		if is_one_byte_text(value) and _length_ok(value, kana_len):
			return value
		raise SpecError(f"{label}：漢字 {kanji_len} 文字以内か、カナ {kana_len} 文字以内にしてください（{value}）")
	if not _length_ok(value, length):
		raise SpecError(f"{label}：文字数が {length} ではありません（{value or '空欄'}）")
	if not value:
		return value
	if attr == "数字" or attr == "文字":
		if not _DIGITS.match(value):
			raise SpecError(f"{label}：数字だけにしてください（{value}）")
	elif attr == "漢字":
		if not is_kanji_text(value):
			bad = "".join(sorted({c for c in value if not _sjis_ok(c)}))
			raise SpecError(f"{label}：使えない文字があります（{bad}）")
	elif attr in ("カナ", "数字/英字/カナ"):
		if not is_one_byte_text(value):
			bad = "".join(sorted({c for c in value if not is_one_byte_text(c)}))
			raise SpecError(f"{label}：半角カナ・英数字以外の文字があります（{bad}）")
	return value


def build_record(kind, values):
	"""{項番: 値} から 1 行を作る。fixed な様式コードは自動で入れる。"""
	rec = layout()[kind]
	out = []
	errors = []
	for field in rec["fields"]:
		value = values.get(field["no"])
		if field["no"] == 1 and rec.get("form_code"):
			value = rec["form_code"]
		try:
			out.append(check_field(field, value))
		except SpecError as e:
			errors.append(str(e))
	if errors:
		raise SpecError("\n".join(errors))
	return ",".join(out)


def render_file(media_values, office_values, data_lines):
	"""SHFD0006.CSV の中身（Shift_JIS のバイト列）。"""
	lines = [build_record("media_management", media_values), OFFICE_MARKER, build_record("office_count", {2: "001"}),
		build_record("office_info", office_values), DATA_MARKER, *data_lines]
	text = CRLF.join(lines) + CRLF
	return to_sjis_text(text).encode("shift_jis")


# --- よく使う項目の分割 ----------------------------------------------------------------------------
def split_office_symbol(symbol):
	"""事業所整理記号（例「01-ケイト」）を (郡市区符号, 事業所記号) に分ける。"""
	s = unicodedata.normalize("NFKC", symbol or "").replace("ー", "-").replace("－", "-").strip()
	m = re.match(r"^(\d{2})-?(.+)$", s)
	if not m:
		raise SpecError(f"事業所整理記号の形が違います（{symbol}）。「01-ケイト」のように入力してください")
	return m.group(1), half_kana(m.group(2)).replace(" ", "")


def split_pension_no(number):
	"""基礎年金番号（10 桁）を (課所符号 4 桁, 一連番号 6 桁) に分ける。"""
	digits = re.sub(r"\D", "", unicodedata.normalize("NFKC", number or ""))
	if not digits:
		return "", ""
	if len(digits) != 10:
		raise SpecError(f"基礎年金番号は 10 桁です（{number}）")
	return digits[:4], digits[4:]


def split_postal(code):
	digits = re.sub(r"\D", "", unicodedata.normalize("NFKC", code or ""))
	if not digits:
		return "", ""
	if len(digits) != 7:
		raise SpecError(f"郵便番号は 7 桁です（{code}）")
	return digits[:3], digits[3:]


def split_phone(phone):
	"""電話番号を (局番1, 局番2, 局番3) に分ける。ハイフン区切りで入力してもらう。"""
	parts = [p for p in re.split(r"[-‐－ー()（） ]+", unicodedata.normalize("NFKC", phone or "")) if p]
	if len(parts) != 3:
		raise SpecError(f"電話番号は「03-1234-5678」のようにハイフンで 3 つに区切って入力してください（{phone}）")
	return tuple(parts)


def thousand_yen(amount):
	"""標準報酬月額を千円単位の 4 桁にする（例 300000 → 0300）。"""
	if not amount:
		return ""
	return f"{int(amount) // 1000:04d}"


def yen(amount, cap=9999999):
	"""金額（円）。1 千万円以上は 9999999。"""
	value = int(amount or 0)
	return str(min(max(value, 0), cap))
