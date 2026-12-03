frappe.provide("cad_quote.preview");

frappe.ui.form.on("CAD Quote Request", {
	refresh(frm) {
		cad_quote.preview.sync(frm);
	},

	on_tab_change(frm) {
		cad_quote.preview.sync(frm);
	},

	on_hide(frm) {
		cad_quote.preview.destroy(frm);
	},
});

/** Builds the Preview tab when it is open; the three.js bundle loads only then. */
cad_quote.preview.sync = async function (frm) {
	const field = frm.get_field("preview_view");
	if (!field) {
		return;
	}
	if (frm.is_new()) {
		cad_quote.preview.destroy(frm);
		const message = __("Save the request to preview its files.");
		field.$wrapper.html(`<p class="text-muted">${frappe.utils.escape_html(message)}</p>`);
		return;
	}
	const key = `${frm.doc.name}|${frm.doc.modified}`;
	const is_open = frm.get_active_tab()?.df?.fieldname === "preview_tab";
	if (!is_open || frm.cad_quote_preview_key === key) {
		return;
	}
	cad_quote.preview.destroy(frm);
	frm.cad_quote_preview_key = key;
	field.$wrapper.html(
		`<div class="es-skeleton" style="height: 420px" aria-hidden="true"></div>`
	);
	await frappe.require("cad_quote_viewer.bundle.js");
	if (frm.cad_quote_preview_key !== key) {
		return;
	}
	frm.cad_quote_preview = new cad_quote.PreviewPanel(field.$wrapper.get(0), frm.doc.name);
	await frm.cad_quote_preview.load();
};

/** Frees the WebGL context and observers; the tab is built again when it is next opened. */
cad_quote.preview.destroy = function (frm) {
	frm.cad_quote_preview?.destroy();
	frm.cad_quote_preview = null;
	frm.cad_quote_preview_key = null;
};
