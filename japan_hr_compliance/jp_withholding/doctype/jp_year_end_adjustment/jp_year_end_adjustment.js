frappe.ui.form.on("JP Year End Adjustment", {
	refresh(frm) {
		if (frm.doc.docstatus === 0 && !frm.is_new()) {
			frm.add_custom_button(__("扶養親族を読み込み直す"), () => {
				frappe.call({
					method: "japan_hr_compliance.jp_withholding.doctype.jp_year_end_adjustment.jp_year_end_adjustment.reload_family",
					args: { name: frm.doc.name },
				}).then(() => frm.reload_doc());
			});
		}
		frm.set_query("target_slip", () => ({
			filters: { employee: frm.doc.employee, docstatus: 0 },
		}));
	},
});
