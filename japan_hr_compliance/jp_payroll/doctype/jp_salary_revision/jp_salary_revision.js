frappe.ui.form.on("JP Salary Revision", {
	refresh(frm) {
		if (frm.doc.docstatus === 0) {
			frm.add_custom_button(__("対象者を集める"), () => {
				if (!frm.doc.company || !frm.doc.effective_date) {
					frappe.msgprint(__("会社と改定日を入れてください"));
					return;
				}
				const run = () => frm.call("get_employees").then(() => {
					frm.refresh_fields();
					frm.dirty();
				});
				if ((frm.doc.employees || []).length) {
					frappe.confirm(__("今の対象者の行を消して、集め直します。よろしいですか？"), run);
				} else run();
			});
		}
		if (frm.doc.docstatus === 0 && !frm.is_new()) {
			frm.set_intro(__("確定すると、改定日から有効な給与体系の割当を対象者ごとに作ります。"), "blue");
		}
	},
});
