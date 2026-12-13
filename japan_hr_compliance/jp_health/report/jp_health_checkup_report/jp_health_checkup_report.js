frappe.query_reports["JP Health Checkup Report"] = {
	filters: [
		{ fieldname: "company", label: __("会社"), fieldtype: "Link", options: "Company", reqd: 1, default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "workplace", label: __("事業場"), fieldtype: "Link", options: "JP Workplace", reqd: 1 },
		{ fieldname: "from_date", label: __("健診年月日（から）"), fieldtype: "Date", reqd: 1 },
		{ fieldname: "to_date", label: __("健診年月日（まで）"), fieldtype: "Date", reqd: 1 },
		{ fieldname: "checkup_type", label: __("健康診断の種類"), fieldtype: "Select", options: ["定期健康診断", "特定業務従事者の健康診断"], default: "定期健康診断" },
	],
};
