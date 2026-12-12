"""源泉所得税（所得税及び復興特別所得税）の計算。データベースに依存しない。

- 税額表は国税庁「給与所得の源泉徴収税額表」の月額表と「賞与に対する源泉徴収税額の算出率の表」を
  tax_tables/ に年分ごとに持つ（r8.json＝令和8年分、r9.json＝令和9年分以降）
- 月額表の甲欄には「電算機計算の特例」（財務省告示）も使える
- 金額は円。税額表の税額は 1 円単位（74 万円超の加算額の端数は切捨て）、電算機計算の特例は 10 円未満四捨五入
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal
from functools import lru_cache

KOU = "甲"
OTSU = "乙"
COLUMNS = (KOU, OTSU)

METHOD_TABLE = "税額表"
METHOD_DENSHI = "電算機計算の特例"
METHODS = (METHOD_TABLE, METHOD_DENSHI)

TABLE_DIR = os.path.join(os.path.dirname(__file__), "tax_tables")
TABLE_FILES = ("r8.json", "r9.json")


class TaxTableNotFound(Exception):
	pass


def D(v) -> Decimal:
	return v if isinstance(v, Decimal) else Decimal(str(v or 0))


def floor_yen(v) -> int:
	return int(D(v).quantize(Decimal("1"), rounding=ROUND_DOWN))


@lru_cache(maxsize=None)
def _tables():
	out = []
	for name in TABLE_FILES:
		with open(os.path.join(TABLE_DIR, name), encoding="utf-8") as f:
			out.append(json.load(f))
	return out


def table_for(year: int) -> dict:
	"""支払の年分に使う税額表。"""
	for t in _tables():
		if t["year_from"] <= year and (t["year_to"] is None or year <= t["year_to"]):
			return t
	raise TaxTableNotFound(f"{year} 年分の源泉徴収税額表がありません")


# ---------------------------------------------------------------------------
# 月額表
# ---------------------------------------------------------------------------


def _extra_dependents(tax: int, dependents: int, t: dict) -> int:
	"""扶養親族等が 7 人を超える場合：7 人の税額から 1 人ごとに 1,610 円を控除（0 円未満は 0）。"""
	if dependents > 7:
		tax -= (dependents - 7) * t["extra_dependent"]
	return max(tax, 0)


def monthly_tax(year: int, amount, dependents: int = 0, column: str = KOU, method: str = METHOD_TABLE) -> int:
	"""その月の社会保険料等控除後の給与等の金額（amount）に対する税額（月額表）。"""
	t = table_for(year)
	a = floor_yen(amount)
	if a <= 0:
		return 0
	dependents = max(int(dependents or 0), 0)
	if column == OTSU:
		return _otsu_monthly(t, a, dependents)
	if method == METHOD_DENSHI:
		return denshi_tax(year, a, dependents)
	n = min(dependents, 7)
	if a < t["kou_zero_under"]:
		return 0
	anchors = t["anchors"]
	if a < anchors[0][0]:
		row = next(r for r in t["monthly"] if r[0] <= a < r[1])
		return _extra_dependents(row[2][n], dependents, t)
	# 74 万円以上：直前の基準額の税額に、超える金額 × 率を加算
	base_amount, base_taxes = anchors[0]
	rate = None
	for (amt, taxes), (over_from, over_rate) in zip(anchors, t["kou_over"]):
		if a >= amt:
			base_amount, base_taxes, rate = amt, taxes, over_rate
	tax = base_taxes[n] + floor_yen(D(a - base_amount) * D(rate))
	return _extra_dependents(tax, dependents, t)


def _otsu_monthly(t: dict, a: int, dependents: int) -> int:
	if a < t["kou_zero_under"]:
		tax = floor_yen(D(a) * D(t["otsu_rate_under"]))
	elif a < t["anchors"][0][0]:
		tax = next(r for r in t["monthly"] if r[0] <= a < r[1])[3]
	else:
		base, base_tax, rate = t["otsu_over"][0]
		for amt, amt_tax, over_rate in t["otsu_over"]:
			if a >= amt:
				base, base_tax, rate = amt, amt_tax, over_rate
		tax = base_tax + floor_yen(D(a - base) * D(rate))
	# 従たる給与の扶養控除等申告書の扶養親族等 1 人ごとに 1,610 円を控除
	return max(tax - dependents * t["extra_dependent"], 0)


def denshi_tax(year: int, amount, dependents: int = 0) -> int:
	"""月額表の甲欄を適用する給与等に対する税額の電算機計算の特例。"""
	p = table_for(year)["denshi"]
	a = D(floor_yen(amount))

	def pick(rows):
		return next(r for r in rows if r[0] <= a and (r[1] is None or a <= r[1]))

	_lo, _hi, rate, add = pick(p["salary_deduction"])
	salary_deduction = (a * D(rate) + D(add)).quantize(Decimal("1"), rounding=ROUND_UP)
	basic = D(pick(p["basic"])[2])
	b = a - salary_deduction - D(p["per_dependent"]) * max(int(dependents or 0), 0) - basic
	if b <= 0:
		return 0
	b = b.quantize(Decimal("1"), rounding=ROUND_DOWN)
	_lo, _hi, rate, sub = next(r for r in p["rates"] if r[0] <= b and (r[1] is None or b <= r[1]))
	tax = b * D(rate) - D(sub)
	return max(int(tax.quantize(Decimal("1E1"), rounding=ROUND_HALF_UP)), 0)


# ---------------------------------------------------------------------------
# 賞与
# ---------------------------------------------------------------------------


@dataclass
class BonusTax:
	tax: int
	rate: Decimal | None  # 算出率の表の率（%）。月額表で計算したときは None
	method: str


def bonus_rate(year: int, prev_month_amount, dependents: int = 0, column: str = KOU) -> Decimal:
	"""前月の社会保険料等控除後の給与等の金額に応じた「賞与の金額に乗ずべき率」（%）。"""
	t = table_for(year)
	thousands = D(floor_yen(prev_month_amount)) / 1000
	if column == OTSU:
		rate = t["otsu_bonus"][0][1]
		for lower, r in t["otsu_bonus"]:
			if thousands >= lower:
				rate = r
		return D(rate)
	n = min(max(int(dependents or 0), 0), 7)
	lowers = t["bonus"]["lowers"][str(n)]
	rates = t["bonus"]["rates"]
	rate = rates[0]
	for lower, r in zip(lowers, rates):
		if thousands >= lower:
			rate = r
	return D(rate)


def bonus_tax(year: int, bonus_amount, prev_month_amount, dependents: int = 0, column: str = KOU,
		method: str = METHOD_TABLE, period_months: int = 6) -> BonusTax:
	"""賞与（社会保険料等控除後）に対する税額。

	prev_month_amount は前月中の給与等の社会保険料等控除後の金額（前月の給与がなければ 0）。
	前月の給与がない、または賞与が前月の金額の 10 倍を超えるときは月額表を使う（算出率の表の備考 4）：
	(賞与 ÷ 6 ＋ 前月の金額) の月額表の税額 − 前月の金額の月額表の税額 の 6 倍。賞与の計算期間が 6 か月を超えるときは 12。
	"""
	bonus = floor_yen(bonus_amount)
	prev = max(floor_yen(prev_month_amount), 0)
	if bonus <= 0:
		return BonusTax(0, None, "")
	if prev <= 0 or bonus > prev * 10:
		k = 12 if period_months > 6 else 6
		m = method if column == KOU else METHOD_TABLE
		share = floor_yen(D(bonus) / k)
		tax = (monthly_tax(year, share + prev, dependents, column, m) - monthly_tax(year, prev, dependents, column, m)) * k
		return BonusTax(max(tax, 0), None, f"月額表（賞与 ÷ {k}）")
	rate = bonus_rate(year, prev, dependents, column)
	return BonusTax(floor_yen(D(bonus) * rate / 100), rate, "算出率の表")


# ---------------------------------------------------------------------------
# 通勤手当の非課税限度額（所令 20 条の 2）
# ---------------------------------------------------------------------------

MEANS_NONE = ""
MEANS_TRANSIT = "交通機関・有料道路"
MEANS_VEHICLE = "自動車・自転車など"
MEANS_BOTH = "交通機関・有料道路と自動車・自転車など"
COMMUTE_MEANS = (MEANS_TRANSIT, MEANS_VEHICLE, MEANS_BOTH)

TRANSIT_CAP = 150000
PARKING_CAP = 5000

# (適用開始日, [(片道の距離の下限 km, 1 か月の限度額)], 駐車場等の料金を加算するか)
VEHICLE_LIMITS = (
	("2025-04-01", ((2, 4200), (10, 7300), (15, 13500), (25, 19700), (35, 25900), (45, 32300), (55, 38700)), False),
	("2026-04-01", ((2, 4200), (10, 7300), (15, 13500), (25, 19700), (35, 25900), (45, 32300), (55, 38700),
		(65, 45700), (75, 52700), (85, 59600), (95, 66400)), True),
)


def vehicle_limit(pay_date: str, distance_km) -> tuple[int, bool]:
	"""交通用具を使う人の 1 か月の非課税限度額と、駐車場等の料金を加算できるか。"""
	rule = None
	for start, steps, parking in VEHICLE_LIMITS:
		if str(pay_date) >= start:
			rule = (steps, parking)
	if rule is None:
		raise TaxTableNotFound(f"{pay_date} に支払う通勤手当の非課税限度額がありません")
	steps, parking = rule
	limit = 0
	for lower, amount in steps:
		if D(distance_km) >= lower:
			limit = amount
	return limit, parking


def commute_nontaxable_limit(pay_date: str, means: str, distance_km=0, fare=0, parking_fee=0) -> int:
	"""1 か月当たりの非課税限度額。fare は交通機関・有料道路の 1 か月当たりの合理的な運賃等の額。"""
	if not means:
		return 0
	fare = floor_yen(fare)
	if means == MEANS_TRANSIT:
		return min(fare, TRANSIT_CAP)
	vehicle, parking_allowed = vehicle_limit(pay_date, distance_km)
	parking = min(floor_yen(parking_fee), PARKING_CAP) if parking_allowed and vehicle > 0 else 0
	if means == MEANS_VEHICLE:
		return vehicle + parking
	return min(fare + vehicle + parking, TRANSIT_CAP)
