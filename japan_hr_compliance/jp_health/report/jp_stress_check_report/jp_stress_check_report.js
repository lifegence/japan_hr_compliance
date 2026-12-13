frappe.query_reports["JP Stress Check Report"] = {
	filters: [
		{ fieldname: "company", label: __("会社"), fieldtype: "Link", options: "Company", reqd: 1, default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "workplace", label: __("事業場"), fieldtype: "Link", options: "JP Workplace", reqd: 1 },
		{ fieldname: "fiscal_year", label: __("実施年度"), fieldtype: "Int", reqd: 1, default: new Date().getFullYear() },
	],
};
