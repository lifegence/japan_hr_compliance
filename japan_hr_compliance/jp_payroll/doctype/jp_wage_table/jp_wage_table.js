frappe.ui.form.on("JP Wage Table", {
	onload_post_render(frm) {
		const field = frm.fields_dict.gen_pitch;
		if (!field || field.$wrapper.find(".jp-make-steps").length) return;
		$(`<button class="btn btn-sm btn-default mt-2 jp-make-steps">${__("号俸を作る")}</button>`)
			.appendTo(field.$wrapper)
			.on("click", () =>
				frm.call("make_steps").then(() => {
					frm.refresh_fields();
					frm.dirty();
					frappe.show_alert({ message: __("号俸を作りました。保存してください"), indicator: "green" });
				})
			);
	},
});
