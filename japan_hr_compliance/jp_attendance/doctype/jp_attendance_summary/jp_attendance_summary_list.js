frappe.listview_settings["JP Attendance Summary"] = {
	onload(listview) {
		listview.page.add_inner_button(__("月次集計をまとめて作る"), () => {
			const d = new frappe.ui.Dialog({
				title: __("月次集計をまとめて作る"),
				fields: [
					{ fieldname: "company", fieldtype: "Link", options: "Company", label: __("会社"), reqd: 1,
						default: frappe.defaults.get_user_default("Company") },
					{ fieldname: "month", fieldtype: "Date", label: __("対象月（月内の任意の日）"), reqd: 1,
						default: frappe.datetime.add_months(frappe.datetime.month_start(), -1) },
				],
				primary_action_label: __("作る"),
				primary_action: (values) => {
					frappe.call({ method: "japan_hr_compliance.jp_attendance.summary.make_summaries", args: values, freeze: true })
						.then(({ message }) => {
							d.hide();
							frappe.show_alert({ message: __("{0} 件の月次集計を作りました", [message]), indicator: "green" });
							listview.refresh();
						});
				},
			});
			d.show();
		});
	},
};
