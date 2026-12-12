frappe.listview_settings["JP Resident Tax"] = {
	onload(listview) {
		listview.page.add_inner_button(__("通知を取り込む"), () => {
			const d = new frappe.ui.Dialog({
				title: __("特別徴収税額の通知を取り込む"),
				fields: [
					{ fieldname: "fiscal_year", fieldtype: "Int", label: __("年度"), reqd: 1,
						default: new Date().getMonth() >= 5 ? new Date().getFullYear() : new Date().getFullYear() - 1,
						description: __("例：2026（2026 年 6 月〜2027 年 5 月）") },
					{ fieldname: "file_url", fieldtype: "Attach", label: __("CSV"), reqd: 1,
						description: __("列：従業員、年税額、6月分、7月分（任意：8月分〜5月分、市区町村コード、市区町村、指定番号）。UTF-8 または Shift_JIS") },
				],
				primary_action_label: __("取り込む"),
				primary_action(values) {
					frappe.call({
						method: "japan_hr_compliance.jp_withholding.resident_tax.import_notices",
						args: values,
						freeze: true,
					}).then((r) => {
						d.hide();
						const m = r.message || {};
						frappe.msgprint(__("作成 {0} 件、更新 {1} 件", [(m.created || []).length, (m.updated || []).length]));
						listview.refresh();
					});
				},
			});
			d.show();
		});
	},
};
