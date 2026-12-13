const SIF = "japan_hr_compliance.jp_social_insurance.doctype.jp_si_filing.jp_si_filing.";
const REASON_TYPES = ["届出書の作成（社会保険）"];

frappe.ui.form.on("JP SI Filing", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("対象者を集める"), () =>
			frm.call("collect").then((r) => {
				frm.reload_doc();
				const v = r.message || {};
				frappe.show_alert({ message: __("作成できる {0} 件・エラー {1} 件", [v.ok, v.error]), indicator: v.error ? "orange" : "green" });
			})
		);
		if (frm.doc.ok_count && !frm.doc.error_count && !frm.is_dirty()) {
			frm.add_custom_button(__("CSV を作成"), () => {
				const go = (args) => open_url_post("/api/method/" + SIF + "download", { name: frm.doc.name, ...args });
				if (!frm.doc.include_my_number) return go({});
				frappe.prompt(
					[
						{ fieldname: "reason_type", fieldtype: "Select", label: __("理由の区分"), options: REASON_TYPES, default: REASON_TYPES[0], reqd: 1 },
						{ fieldname: "reason", fieldtype: "Small Text", label: __("理由（具体的な事務の内容）"), reqd: 1 },
					],
					(v) => go(v),
					__("個人番号を含めて作成（事務取扱担当者）")
				);
			}).addClass("btn-primary");
		}
		if (frm.doc.error_count) {
			frm.dashboard.set_headline(__("エラーの {0} 人を直すと CSV を作成できます（対象者の表の「内容」）。", [frm.doc.error_count]), "orange");
		}
	},
});
