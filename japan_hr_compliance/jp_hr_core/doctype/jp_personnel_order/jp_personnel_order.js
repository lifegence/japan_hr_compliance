frappe.ui.form.on("JP Personnel Order", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		["辞令", "異動通知書"].forEach((type) =>
			frm.add_custom_button(type, () =>
				frappe
					.call("japan_hr_compliance.jp_hr_core.doctype.jp_hr_certificate.jp_hr_certificate.make_from_order", {
						personnel_order: frm.doc.name,
						certificate_type: type,
					})
					.then((r) => frappe.set_route("Form", "JP HR Certificate", r.message)),
				__("作成")
			)
		);
	},
});
