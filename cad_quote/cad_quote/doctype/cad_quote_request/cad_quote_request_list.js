const STATUS_COLORS = {
	Draft: "gray",
	Queued: "orange",
	Processing: "blue",
	"Ready for Review": "green",
	Failed: "red",
};

frappe.listview_settings["CAD Quote Request"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		return [__(doc.status), STATUS_COLORS[doc.status] || "gray", `status,=,${doc.status}`];
	},
};
