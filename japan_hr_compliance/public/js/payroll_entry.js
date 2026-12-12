// 給与計算（Payroll Entry）：給与明細の交付と振込データ（JP Payroll）
frappe.ui.form.on("Payroll Entry", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		frm.add_custom_button(__("給与明細を交付"), () => {
			frappe.confirm(__("確定した給与明細を交付します。電子交付を承諾した人にはメールで送り、それ以外の人は書面交付の対象にします。"), () => {
				frappe.call({ method: "japan_hr_compliance.jp_payroll.delivery.deliver_payslips",
					args: { payroll_entry: frm.doc.name }, freeze: true })
					.then(({ message: r }) => {
						frappe.msgprint({ title: __("給与明細の交付"), indicator: "green", message:
							__("メールで送った人：{0}<br>書面で交付する人：{1}<br>交付済みのため送らなかった人：{2}",
								[r.email.length, r.paper.join("、") || "なし", r.skipped.length]) });
					});
			});
		}, __("日本の給与"));
		frm.add_custom_button(__("振込データを作る"), () => {
			const d = new frappe.ui.Dialog({
				title: __("振込データを作る"),
				fields: [
					{ fieldname: "transfer_date", fieldtype: "Date", label: __("振込日"), reqd: 1, default: frm.doc.posting_date },
					{ fieldname: "kind", fieldtype: "Select", label: __("種類"), options: ["給与振込", "賞与振込"], default: "給与振込", reqd: 1 },
				],
				primary_action_label: __("作る"),
				primary_action: (values) => {
					frappe.call({ method: "japan_hr_compliance.jp_payroll.delivery.make_transfer_file",
						args: { payroll_entry: frm.doc.name, ...values }, freeze: true })
						.then(({ message: r }) => {
							d.hide();
							frm.reload_doc();
							frappe.msgprint({ title: __("振込データ"), indicator: "green", message:
								__("{0} 件、合計 {1} 円のデータを添付しました。<br>現金払いの人：{2}<br><a href='{3}'>ダウンロード</a>",
									[r.count, format_number(r.total, null, 0), r.cash.join("、") || "なし", r.file_url]) });
						});
				},
			});
			d.show();
		}, __("日本の給与"));
	},
});
