"""健康診断・ストレスチェックのロールを用意する。

担当者が記録の従業員・事業場を選べるよう、Employee は選択（select）だけ、JP Workplace は閲覧を与える。
Employee の閲覧は与えない（住所などを見せない）。
"""

import frappe
from frappe.permissions import add_permission, update_permission_property

from japan_hr_compliance.jp_health.common import HEALTH_OFFICER, STRESS_IMPLEMENTER

LINKED = {"Employee": ("select",), "JP Workplace": ("select", "read")}


def after_migrate():
	for role in (HEALTH_OFFICER, STRESS_IMPLEMENTER):
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(ignore_permissions=True)
		for doctype, rights in LINKED.items():
			if not frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": role, "permlevel": 0}):
				add_permission(doctype, role, 0)
				# add_permission は read を付けるので、select だけの場合は外す
				update_permission_property(doctype, role, 0, "read", 1 if "read" in rights else 0, validate=False)
				update_permission_property(doctype, role, 0, "select", 1, validate=False)
		frappe.clear_cache(doctype="Employee")
