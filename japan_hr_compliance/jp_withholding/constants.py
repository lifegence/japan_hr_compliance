"""源泉所得税・住民税（JP Withholding）の定数。"""

from japan_hr_compliance.jp_withholding import calc

# 控除の種別（Salary Component.jp_withholding_kind）
INCOME_TAX = "源泉所得税"
RESIDENT_TAX = "住民税"
KINDS = (INCOME_TAX, RESIDENT_TAX)
YEAR_END_COLLECT = "年末調整による徴収"
YEAR_END_REFUND = "年末調整による還付"
ALL_KINDS = KINDS + (YEAR_END_COLLECT, YEAR_END_REFUND)
# (種別, 略称, 種類)
COMPONENTS = ((INCOME_TAX, "JPWHT", "Deduction"), (RESIDENT_TAX, "JPRES", "Deduction"),
	(YEAR_END_COLLECT, "JPYEC", "Deduction"), (YEAR_END_REFUND, "JPYER", "Earning"))

# 所得税の区分（Salary Component.jp_tax_class）
TAXABLE = "課税"
COMMUTE = "非課税（通勤手当）"
NONTAXABLE = "非課税（その他）"
TAX_CLASSES = (TAXABLE, COMMUTE, NONTAXABLE)

# 本人の区分（Employee）
SELF_DISABILITY = ("", "障害者", "特別障害者")
SELF_WIDOW = ("", "寡婦", "ひとり親")

# 扶養親族等の数に数える税の区分（JP Dependent Income.tax_class）
DEPENDENT_TAX_CLASSES = ("源泉控除対象配偶者", "控除対象扶養親族")
SPECIFIED_RELATIVE = "特定親族"
SPECIFIED_RELATIVE_INCOME_LIMIT = 1000000  # 源泉控除対象親族になる特定親族の合計所得金額の上限
DISABLED_CLASSES = ("一般障害者", "特別障害者", "同居特別障害者")

COLUMNS = calc.COLUMNS
METHODS = calc.METHODS
COMMUTE_MEANS = calc.COMMUTE_MEANS
