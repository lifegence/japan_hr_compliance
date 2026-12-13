const OT = "japan_hr_compliance.jp_attendance.doctype.jp_overtime_request.jp_overtime_request.";
const STATUS_COLOR = { 下書き: "gray", 申請中: "orange", 差戻し: "yellow", 承認: "green", 却下: "red", 取消: "gray" };

frappe.ui.form.on("JP Overtime Request", {
	refresh(frm) {
		const d = frm.doc;
		if (d.warning) frm.dashboard.set_headline(d.warning.replace(/\n/g, "<br>"), "orange");
		if (frm.is_new()) return;
		if (!frm.is_dirty()) frm.page.set_indicator(__(d.status), STATUS_COLOR[d.status] || "gray");
		const me = frappe.session.user;
		const call = (method, args) =>
			frappe.call({ method: OT + method, args: { name: d.name, ...args } }).then(() => frm.reload_doc());

		if (d.docstatus === 0 && ["下書き", "差戻し"].includes(d.status) && !frm.is_dirty()) {
			frm.add_custom_button(__("申請する"), () => call("apply")).addClass("btn-primary");
		}
		if (d.docstatus === 0 && d.status === "申請中") {
			if (d.owner === me) frm.add_custom_button(__("取り下げる"), () => call("withdraw"));
			if (d.approver === me || frappe.user.has_role(["HR Manager", "JP HR User", "System Manager"])) {
				frm.add_custom_button(__("承認"), () => call("decide", { action: "承認" }), __("判断"));
				["差戻し", "却下"].forEach((action) =>
					frm.add_custom_button(action, () =>
						frappe.prompt(
							{ fieldname: "comment", fieldtype: "Small Text", label: __("理由"), reqd: 1 },
							(v) => call("decide", { action, comment: v.comment }),
							action
						), __("判断"))
				);
			}
		}
		if (d.docstatus === 0 && d.status === "申請中") frm.disable_form();
		// 実績は日が過ぎてから照合する
		if (d.docstatus === 1 && d.status === "承認" && d.work_date < frappe.datetime.get_today()) {
			frappe.call({ method: OT + "actual", args: { name: d.name } }).then((r) => {
				const v = r.message;
				if (!v) return;
				const text = __("承認 {0} 時間・実績（所定外）{1} 時間・差 {2} 時間", [v.approved, v.actual, v.diff]);
				frm.dashboard.add_comment(v.result ? `${text}（${__(v.result)}）` : text, v.result === "申請超過" ? "red" : "blue", true);
			});
		}
	},
});
