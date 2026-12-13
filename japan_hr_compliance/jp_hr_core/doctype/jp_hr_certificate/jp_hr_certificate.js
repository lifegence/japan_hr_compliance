frappe.ui.form.on("JP HR Certificate", {
	refresh(frm) {
		frm.set_query("contract", () => ({ filters: { employee: frm.doc.employee, docstatus: 1, fixed_term: 1 } }));
		frm.set_query("personnel_order", () => ({ filters: { employee: frm.doc.employee, docstatus: 1 } }));
		if (frm.doc.requested_by_employee && frm.doc.docstatus === 0) {
			frm.dashboard.set_headline(__("本人からの請求です。内容を確かめて交付してください。"), "blue");
		}
		if (frm.doc.notice_warning) {
			frm.dashboard.set_headline(frm.doc.notice_warning, "orange");
		}
	},
});
