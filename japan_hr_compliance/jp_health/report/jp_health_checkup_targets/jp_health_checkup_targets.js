frappe.query_reports["JP Health Checkup Targets"] = {
	filters: [
		{ fieldname: "company", label: __("会社"), fieldtype: "Link", options: "Company", reqd: 1, default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "workplace", label: __("事業場"), fieldtype: "Link", options: "JP Workplace" },
		{ fieldname: "on_date", label: __("基準日"), fieldtype: "Date", reqd: 1, default: frappe.datetime.get_today() },
		{ fieldname: "only_due", label: __("期限が近い・過ぎた人だけ"), fieldtype: "Check", default: 1 },
	],
	onload(report) {
		report.page.add_inner_button(__("案内・督促を送る"), () => {
			const f = report.get_values();
			frappe.confirm(__("期限が近い・過ぎた対象者に、健康診断の案内・督促を通知します。よろしいですか？"), () =>
				frappe.call({
					method: "japan_hr_compliance.jp_health.common.send_checkup_reminders",
					args: { company: f.company, on_date: f.on_date, workplace: f.workplace },
					freeze: true,
				}).then((r) => {
					const m = r.message;
					let msg = __("{0} 人に通知しました", [m.notified]);
					if (m.no_user) msg += __("。ユーザーのない {0} 人には、別の方法で案内してください", [m.no_user]);
					frappe.msgprint(msg);
					report.refresh();
				})
			);
		});
	},
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "state" && data) {
			if (data.state === __("期限超過")) value = `<span class="text-danger">${value}</span>`;
			else if (data.state === __("期限が近い")) value = `<span class="text-warning">${value}</span>`;
		}
		return value;
	},
};
