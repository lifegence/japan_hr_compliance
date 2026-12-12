"""時間外労働・休日労働の計算と、36 協定・法定の上限との照合（frappe に依存しない純粋な計算）。

- 時間外労働（法定時間外）：1 日 8 時間を超えた時間と、週 40 時間を超えた時間（1 日の超過分を除いて数える）。
- 休日労働：法定休日（週 1 日）に働いた時間。時間外労働には含めない。
- フレックスタイム制（清算期間 1 か月）：月の労働時間のうち、法定労働時間の総枠（40 時間 × 暦日数 ÷ 7）を超えた時間。
- 上限（労基法 第36条）
    - 36 協定の限度時間：月 45 時間・年 360 時間（1 年単位の変形労働時間制は月 42 時間・年 320 時間）
    - 特別条項：年 720 時間以内、月 45 時間（42 時間）を超えられるのは年 6 か月まで
    - 時間外労働と休日労働の合計：月 100 時間未満、2〜6 か月の平均 80 時間以内（特別条項の有無にかかわらず）
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

DAILY_LIMIT = 8.0
WEEKLY_LIMIT = 40.0
MONTHLY_TOTAL_LIMIT = 100.0  # 時間外＋休日、未満
AVERAGE_LIMIT = 80.0  # 時間外＋休日、2〜6 か月平均、以内
SPECIAL_ANNUAL_MAX = 720.0
SPECIAL_MONTHS_MAX = 6

LEVEL_NOTICE = "注意"
LEVEL_PROJECTED = "超過見込み"
LEVEL_EXCEEDED = "超過"
LEVELS = (LEVEL_NOTICE, LEVEL_PROJECTED, LEVEL_EXCEEDED)

T_MONTHLY = "時間外労働（月）"
T_ANNUAL = "時間外労働（年）"
T_SPECIAL_MONTHLY = "特別条項の上限（月）"
T_SPECIAL_COUNT = "月の限度時間を超える回数"
T_TOTAL_100 = "時間外＋休日労働（月100時間）"
T_AVERAGE_80 = "時間外＋休日労働（2〜6か月平均80時間）"


def week_start_of(d, week_start):
	"""d を含む週の初日。week_start は 0=月曜 … 6=日曜。"""
	return d - timedelta(days=(d.weekday() - week_start) % 7)


def daily_overtime(hours, legal_holiday, week_start=6):
	"""日ごとの (時間外労働, 休日労働)。

	hours: {date: 労働時間}。週 40 時間の判定のため、対象期間を含む週の初日からの記録を渡す。
	legal_holiday: 法定休日の曜日（0=月曜 … 6=日曜）。
	"""
	result = {}
	weekly = {}
	for d in sorted(hours):
		h = max(0.0, float(hours[d] or 0))
		if d.weekday() == legal_holiday:
			result[d] = (0.0, h)
			continue
		key = week_start_of(d, week_start)
		acc = weekly.get(key, 0.0)
		day_ot = max(0.0, h - DAILY_LIMIT)
		regular = h - day_ot
		week_ot = max(0.0, min(regular, acc + regular - WEEKLY_LIMIT))
		weekly[key] = acc + regular - week_ot
		result[d] = (day_ot + week_ot, 0.0)
	return result


def flex_overtime(hours, year, month, legal_holiday):
	"""フレックスタイム制（清算期間 1 か月）の (時間外労働, 休日労働)。"""
	days = days_in_month(year, month)
	total = holiday = 0.0
	for d, h in hours.items():
		if (d.year, d.month) != (year, month):
			continue
		if d.weekday() == legal_holiday:
			holiday += float(h or 0)
		else:
			total += float(h or 0)
	return max(0.0, total - WEEKLY_LIMIT * days / 7), holiday


def days_in_month(year, month):
	nxt = date(year + (month == 12), month % 12 + 1, 1)
	return (nxt - date(year, month, 1)).days


def month_key(d):
	return (d.year, d.month)


def months_back(year, month, n):
	"""(year, month) を含めて n か月分を古い順に。"""
	out = []
	for _ in range(n):
		out.append((year, month))
		year, month = (year - 1, 12) if month == 1 else (year, month - 1)
	return list(reversed(out))


@dataclass
class Agreement:
	monthly_limit: float = 45.0
	annual_limit: float = 360.0
	special_clause: bool = False
	special_monthly_limit: float = 0.0  # 時間外＋休日
	special_annual_limit: float = 0.0
	special_months: int = 0
	warning_ratio: float = 0.8


@dataclass
class Finding:
	type: str
	level: str
	value: float
	limit: float
	projected: bool = False


@dataclass
class MonthStatus:
	"""照合の対象となる月の実績と見込み。

	months: {(年, 月): (時間外, 休日)}。当月を含み、協定の期間の初月から（平均の判定には過去 5 か月も）。
	year_months: 協定の年に属する月の一覧（年の上限と回数の判定に使う）。
	"""
	current: tuple
	months: dict
	year_months: list
	projected: tuple = None  # 当月の (時間外, 休日) の月末の見込み
	findings: list = field(default_factory=list)


def _level(actual, projected, limit, ratio, strict=False):
	"""実績・見込みと上限から段階を決める。strict は「未満」の上限（月 100 時間）。"""
	over = (lambda v: v >= limit) if strict else (lambda v: v > limit)
	if over(actual):
		return LEVEL_EXCEEDED, False
	if projected is not None and over(projected):
		return LEVEL_PROJECTED, True
	if actual >= limit * ratio:
		return LEVEL_NOTICE, False
	return None, False


def check(agreement, status):
	"""当月について上限との照合結果（Finding の一覧）を返す。"""
	a = agreement
	ratio = a.warning_ratio
	cur = status.current
	ot, hol = status.months.get(cur, (0.0, 0.0))
	p_ot, p_hol = status.projected if status.projected else (ot, hol)
	findings = []

	def add(type_, actual, projected, limit, strict=False):
		level, by_projection = _level(actual, projected, limit, ratio, strict)
		if level:
			findings.append(Finding(type_, level, round(projected if by_projection else actual, 2), limit, by_projection))

	# 月の限度時間（特別条項がなければ上限、あれば適用の回数として数える）
	if a.special_clause:
		add(T_SPECIAL_MONTHLY, ot + hol, p_ot + p_hol, a.special_monthly_limit)
		used = sum(1 for m in status.year_months if m != cur and status.months.get(m, (0, 0))[0] > a.monthly_limit)
		if ot > a.monthly_limit:
			used_now, projected_use = used + 1, False
		elif p_ot > a.monthly_limit:
			used_now, projected_use = used + 1, True
		else:
			used_now, projected_use = used, False
		if used_now > a.special_months:
			findings.append(Finding(T_SPECIAL_COUNT, LEVEL_PROJECTED if projected_use else LEVEL_EXCEEDED, used_now, a.special_months, projected_use))
		elif used_now == a.special_months and (ot > a.monthly_limit * ratio or p_ot > a.monthly_limit):
			findings.append(Finding(T_SPECIAL_COUNT, LEVEL_NOTICE, used_now, a.special_months, projected_use))
		annual_limit = a.special_annual_limit
	else:
		add(T_MONTHLY, ot, p_ot, a.monthly_limit)
		annual_limit = a.annual_limit

	# 年の上限
	past = sum(status.months.get(m, (0, 0))[0] for m in status.year_months if m != cur)
	add(T_ANNUAL, past + ot, past + p_ot, annual_limit)

	# 法定：月 100 時間未満
	add(T_TOTAL_100, ot + hol, p_ot + p_hol, MONTHLY_TOTAL_LIMIT, strict=True)

	# 法定：2〜6 か月平均 80 時間以内。最も厳しい（平均の大きい）期間で判定する
	worst = None
	for n in range(2, 7):
		ms = months_back(*cur, n)
		actual = sum(sum(status.months.get(m, (0, 0))) for m in ms) / n
		projected = (sum(sum(status.months.get(m, (0, 0))) for m in ms[:-1]) + p_ot + p_hol) / n
		level, by_projection = _level(actual, projected, AVERAGE_LIMIT, ratio)
		if level and (worst is None or LEVELS.index(level) > LEVELS.index(worst.level)):
			worst = Finding(T_AVERAGE_80, level, round(projected if by_projection else actual, 2), AVERAGE_LIMIT, by_projection)
	if worst:
		findings.append(worst)
	status.findings = findings
	return findings


def project(actual, elapsed_days, total_days):
	"""当月の実績から月末の見込み。経過した所定労働日の平均で残りの所定労働日を見込む。"""
	if not elapsed_days or total_days <= elapsed_days:
		return actual
	return actual / elapsed_days * total_days


def statutory_break(hours):
	"""労基法 第34条の休憩（6 時間を超えると 45 分、8 時間を超えると 1 時間）。"""
	if hours > 8:
		return 1.0
	if hours > 6:
		return 0.75
	return 0.0


# --- 労働時間の集計（変形労働時間制・フレックスタイム制・深夜） ------------------------------------------------
NIGHT_START, NIGHT_END = 22, 5  # 22 時〜翌 5 時（労基法 第37条第4項）
OVER_60 = 60.0  # 月 60 時間を超える時間外労働（割増率 50% 以上）
FLEX_MONTHLY_AVERAGE = 50.0  # 清算期間が 1 か月を超えるとき、各月は週平均 50 時間


def night_hours(start, end):
	"""勤務の開始・終了（datetime）のうち、22 時〜翌 5 時に当たる時間。"""
	if not start or not end or end <= start:
		return 0.0
	total = 0.0
	day = start.date() - timedelta(days=1)
	while day <= end.date():
		from datetime import datetime, time

		n_start = datetime.combine(day, time(NIGHT_START))
		n_end = datetime.combine(day + timedelta(days=1), time(NIGHT_END))
		overlap = (min(end, n_end) - max(start, n_start)).total_seconds()
		if overlap > 0:
			total += overlap / 3600
		day += timedelta(days=1)
	return total


def variable_overtime(days, period_start, period_end, week_start=6):
	"""変形労働時間制（1 か月単位・1 年単位）の時間外労働（昭和63年1月1日 基発第1号の 3 段階）。

	days: {date: (労働時間, 所定労働時間, 法定休日か)}。変形期間の全日（期間外の日は無視する）。
	1. 日：所定が 8 時間を超える日は所定を、それ以外の日は 8 時間を超えた時間
	2. 週：所定が 40 時間を超える週は所定を、それ以外の週は 40 時間を超えた時間（1 の時間を除く）。
	   変形期間に全部が入る週だけを数え、端の週は 3 で扱う
	3. 期間：変形期間の法定労働時間の総枠（40 時間 × 暦日数 ÷ 7）を超えた時間（1・2 の時間を除く）
	戻り値：({date: 日の時間外}, {週の最終日: 週の時間外}, 期間の時間外（期間の末日に計上）)
	"""
	start, end = period_start, period_end
	inside = {d: v for d, v in days.items() if start <= d <= end}
	day_ot = {}
	for d, (worked, scheduled, legal_holiday) in inside.items():
		if legal_holiday:
			day_ot[d] = 0.0
			continue
		base = scheduled if scheduled > DAILY_LIMIT else DAILY_LIMIT
		day_ot[d] = max(0.0, worked - base)
	week_ot = {}
	w = week_start_of(start, week_start)
	if w < start:
		w += timedelta(days=7)
	while w + timedelta(days=6) <= end:
		week = [w + timedelta(days=i) for i in range(7)]
		worked = sum(inside.get(d, (0, 0, False))[0] - day_ot.get(d, 0) for d in week if not inside.get(d, (0, 0, False))[2])
		scheduled = sum(inside.get(d, (0, 0, False))[1] for d in week if not inside.get(d, (0, 0, False))[2])
		frame = scheduled if scheduled > WEEKLY_LIMIT else WEEKLY_LIMIT
		week_ot[week[-1]] = max(0.0, worked - frame)
		w += timedelta(days=7)
	total = sum(v[0] for v in inside.values() if not v[2])
	frame = WEEKLY_LIMIT * ((end - start).days + 1) / 7
	period_ot = max(0.0, total - sum(day_ot.values()) - sum(week_ot.values()) - frame)
	return day_ot, week_ot, period_ot


def flex_period_overtime(monthly_hours, period_months):
	"""清算期間が 1〜3 か月のフレックスタイム制の時間外労働（労基法 第32条の3）。

	monthly_hours: [(年, 月, 法定休日を除く労働時間)]。清算期間の各月を古い順に。月の途中までなら当月まで。
	period_months: 清算期間の月数。
	各月：週平均 50 時間（50 × 暦日数 ÷ 7）を超えた時間。清算期間の最終月：期間の総枠（40 × 暦日数 ÷ 7）を超えた時間から
	各月に数えた時間を引いた残りを加える。1 か月のときは月の総枠を超えた時間。
	戻り値：{(年, 月): 時間外}
	"""
	out = {}
	if period_months == 1:
		for y, m, h in monthly_hours:
			out[(y, m)] = max(0.0, h - WEEKLY_LIMIT * days_in_month(y, m) / 7)
		return out
	counted = 0.0
	for y, m, h in monthly_hours:
		v = max(0.0, h - FLEX_MONTHLY_AVERAGE * days_in_month(y, m) / 7)
		out[(y, m)] = v
		counted += v
	if len(monthly_hours) == period_months:
		y, m, _h = monthly_hours[-1]
		total = sum(h for _y, _m, h in monthly_hours)
		days = sum(days_in_month(yy, mm) for yy, mm, _h in monthly_hours)
		out[(y, m)] += max(0.0, total - WEEKLY_LIMIT * days / 7 - counted)
	return out
