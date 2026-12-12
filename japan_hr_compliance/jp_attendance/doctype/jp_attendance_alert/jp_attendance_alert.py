"""勤怠の警告。日次の確認（jp_attendance.alerts.run）が作り、担当者が対応を記録する。"""

from frappe.model.document import Document


class JPAttendanceAlert(Document):
	pass
