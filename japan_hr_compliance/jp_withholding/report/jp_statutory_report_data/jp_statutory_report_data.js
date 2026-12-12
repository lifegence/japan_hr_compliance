frappe.query_reports["JP Statutory Report Data"] = {
	filters: [
		{ fieldname: "year", label: __("年分"), fieldtype: "Int", reqd: 1, default: new Date().getFullYear() },
		{ fieldname: "company", label: __("会社"), fieldtype: "Link", options: "Company" },
	],
};
