frappe.listview_settings["JP Overtime Request"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const color = { 下書き: "gray", 申請中: "orange", 差戻し: "yellow", 承認: "green", 却下: "red", 取消: "gray" }[doc.status] || "gray";
		return [__(doc.status), color, "status,=," + doc.status];
	},
};
