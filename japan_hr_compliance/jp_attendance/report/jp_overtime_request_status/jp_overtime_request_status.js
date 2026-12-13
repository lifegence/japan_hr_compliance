frappe.query_reports["JP Overtime Request Status"] = {
	filters: [
		{ fieldname: "company", label: __("会社"), fieldtype: "Link", options: "Company", reqd: 1,
			default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "from_date", label: __("開始日"), fieldtype: "Date", reqd: 1, default: frappe.datetime.month_start() },
		{ fieldname: "to_date", label: __("終了日"), fieldtype: "Date", reqd: 1, default: frappe.datetime.add_days(frappe.datetime.get_today(), -1) },
		{ fieldname: "department", label: __("部署"), fieldtype: "Link", options: "Department" },
		{ fieldname: "employee", label: __("従業員"), fieldtype: "Link", options: "Employee" },
		{ fieldname: "tolerance", label: __("許容（分）"), fieldtype: "Int" },
		{ fieldname: "only_issues", label: __("差のある日だけ"), fieldtype: "Check", default: 1 },
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "result" && data && data.result !== __("申請どおり")) value = `<b>${value}</b>`;
		return value;
	},
};
