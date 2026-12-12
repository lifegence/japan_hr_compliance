// 時間外労働の状況（36 協定・法定の上限との照合、未打刻）
frappe.query_reports["JP Overtime Status"] = {
	filters: [
		{ fieldname: "company", label: __("会社"), fieldtype: "Link", options: "Company", reqd: 1,
			default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "as_of", label: __("基準日"), fieldtype: "Date", reqd: 1, default: frappe.datetime.get_today(),
			description: __("この日の前日までの勤怠で集計する") },
		{ fieldname: "workplace", label: __("事業場"), fieldtype: "Link", options: "JP Workplace" },
		{ fieldname: "only_flagged", label: __("警告のある人だけ"), fieldtype: "Check" },
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "judgement" && data) {
			const color = { "超過": "red", "超過見込み": "orange", "注意": "yellow" }[data.judgement];
			if (color) value = `<span class="indicator-pill ${color}">${value}</span>`;
		}
		return value;
	},
};
