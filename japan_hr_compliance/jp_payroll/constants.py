"""給与計算（JP Payroll）の定数。"""

# 給与項目（Salary Component.jp_payroll_kind）
OVERTIME = "時間外手当"
OVER60 = "月60時間超の時間外手当"
HOLIDAY = "休日手当"
NIGHT = "深夜手当"
WITHIN_LEGAL = "法定内残業手当"
ABSENCE = "欠勤控除"

EARNING_KINDS = (OVERTIME, OVER60, HOLIDAY, NIGHT, WITHIN_LEGAL)
DEDUCTION_KINDS = (ABSENCE,)
KINDS = EARNING_KINDS + DEDUCTION_KINDS

# 給与項目の名前・略称・種類
COMPONENTS = (
	(OVERTIME, "JPOT", "Earning"),
	(OVER60, "JPOT60", "Earning"),
	(HOLIDAY, "JPHOL", "Earning"),
	(NIGHT, "JPNGT", "Earning"),
	(WITHIN_LEGAL, "JPINL", "Earning"),
	(ABSENCE, "JPABS", "Deduction"),
)

PRINT_FORMAT = "JP Salary Slip"
DELIVERY_EMAIL = "電子交付（メール）"
DELIVERY_PAPER = "書面交付"
