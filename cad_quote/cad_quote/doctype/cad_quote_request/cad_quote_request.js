const UPDATE_EVENT = "cad_quote_request_update";
const ACTIVE_STATUSES = ["Queued", "Processing"];
const GENERATE_STATUSES = ["Draft", "Failed", "Ready for Review"];
const STALE_AFTER_MINUTES = 15;
const SEVERITY_COLORS = { error: "red", warn: "orange", info: "gray" };
const ACTIONS = __("Actions");

frappe.ui.form.on("CAD Quote Request", {
	setup() {
		frappe.meta.get_docfield("CAD Quote Flag", "severity").formatter = format_severity;
	},

	refresh(frm) {
		listen_for_updates(frm);
		if (frm.is_new()) {
			return;
		}
		show_headlines(frm);
		show_summary(frm);
		add_buttons(frm);
	},

	on_hide(frm) {
		frappe.realtime.off(UPDATE_EVENT, frm.cad_quote_update_handler);
	},
});

function format_severity(value) {
	if (!value) {
		return "";
	}
	const color = SEVERITY_COLORS[value] || "gray";
	return `<span class="indicator-pill ${color}">${frappe.utils.escape_html(__(value))}</span>`;
}

function listen_for_updates(frm) {
	frappe.realtime.off(UPDATE_EVENT, frm.cad_quote_update_handler);
	frm.cad_quote_update_handler = (data) => {
		if (data.name !== frm.doc.name) {
			return;
		}
		if (frm.is_dirty()) {
			const status = frappe.utils.escape_html(__(data.status));
			frappe.show_alert({
				message: __("This request is now {0}; reload to see it", [status]),
			});
			return;
		}
		frm.reload_doc();
	};
	frappe.realtime.on(UPDATE_EVENT, frm.cad_quote_update_handler);
}

function show_headlines(frm) {
	const escape = frappe.utils.escape_html;
	if (has_unreadable_data(frm)) {
		const message = __("Stored data could not be read — Generate again");
		frm.dashboard.set_headline_alert(escape(message), "red");
	}
	if (frm.doc.status === "Failed" && frm.doc.error) {
		const message = `<b>${escape(__("Failed"))}:</b> ${escape(frm.doc.error)}`;
		frm.dashboard.set_headline_alert(message, "red");
	}
	if (is_active(frm)) {
		const message = __(
			"Parsing and pricing run in the background; this form reloads when they finish."
		);
		frm.dashboard.set_headline_alert(escape(message), "blue");
	}
	if (has_estimated_weld(frm)) {
		const message = __("Weld length is an estimate — enter a weld override and Reprice");
		frm.dashboard.set_headline_alert(`<b>WELD_ESTIMATED:</b> ${escape(message)}`, "orange");
	}
}

function show_summary(frm) {
	const assemblies = frm.doc.assemblies || [];
	if (!assemblies.length) {
		return;
	}
	const quantities = get_quantities(frm);
	const header = [__("Assembly"), __("Weld used (mm)"), __("Weld source")]
		.concat(quantities.map((quantity, index) => get_quantity_label(quantity, index)))
		.map((label) => `<th>${frappe.utils.escape_html(label)}</th>`)
		.join("");
	const rows = assemblies.map((row) => get_summary_row(row, quantities)).join("");
	const html = `<table class="table table-bordered table-sm">
		<thead><tr>${header}</tr></thead><tbody>${rows}</tbody></table>
		<p class="text-muted small">${frappe.utils.escape_html(
			__("Quoted unit price per quantity break; the quoted column goes on the Quotation.")
		)}</p>`;
	frm.dashboard.add_section(html, __("Quantity Breaks"));
	frm.dashboard.show();
}

function get_summary_row(row, quantities) {
	const escape = frappe.utils.escape_html;
	const tiers = parse_json(row.tier_prices) || {};
	const prices = quantities.map((quantity) => {
		const price = tiers[quantity] && tiers[quantity].quoted_unit_price;
		return `<td class="text-right">${price == null ? "–" : format_currency(price)}</td>`;
	});
	const weld = row.weld_length_mm == null ? "–" : format_number(row.weld_length_mm, null, 1);
	return `<tr><td>${escape(row.drawing_number)}</td><td class="text-right">${escape(weld)}</td>
		<td>${escape(get_weld_source(row))}</td>${prices.join("")}</tr>`;
}

function get_weld_source(row) {
	const estimate = row.weld_estimated_length;
	const estimate_text = estimate == null ? "–" : format_number(estimate, null, 1);
	if (row.weld_override) {
		return __("Override (estimate {0})", [estimate_text]);
	}
	return __("Estimate");
}

function get_quantities(frm) {
	const quantities = (frm.doc.quantities || "")
		.split(",")
		.map((text) => text.trim())
		.filter(Boolean)
		.map((text) => String(Number(text)));
	return [...new Set(quantities)];
}

function get_quantity_label(quantity, index) {
	return index === 0 ? __("Qty {0} (quoted)", [quantity]) : __("Qty {0}", [quantity]);
}

function parse_json(text) {
	try {
		return text ? JSON.parse(text) : {};
	} catch {
		return null;
	}
}

function has_unreadable_data(frm) {
	const texts = (frm.doc.assemblies || []).map((row) => row.tier_prices);
	return texts.concat([frm.doc.overrides]).some((text) => parse_json(text) === null);
}

function add_buttons(frm) {
	const status = frm.doc.status;
	const has_parts = (frm.doc.parts || []).length > 0;
	if (can_generate(frm)) {
		add_button(frm, get_generate_label(frm), () => confirm_generate(frm), status === "Draft");
	}
	if (["Ready for Review", "Failed"].includes(status) && has_parts && !has_error_flags(frm)) {
		const button = add_button(frm, __("Reprice"), () => call_request_method(frm, "reprice"));
		button?.attr(
			"title",
			__("Prices again with the current CAD Quote Settings; files are not re-read")
		);
	}
	if (status === "Ready for Review" && !has_error_flags(frm)) {
		add_button(frm, __("Create Quotation"), () => confirm_create_quotation(frm), true);
	}
	if (frm.doc.quotation) {
		add_button(frm, __("Open Quotation"), () =>
			frappe.set_route("Form", "Quotation", frm.doc.quotation)
		);
	}
	if (!is_active(frm) && get_stale_override_parts(frm).length) {
		add_button(frm, __("Clear Old Override"), () => prompt_clear_override(frm));
	}
}

function add_button(frm, label, action, is_primary = false) {
	if (is_primary) {
		return frm.add_custom_button(label, action, null, "primary");
	}
	return frm.add_custom_button(label, action, ACTIONS);
}

function can_generate(frm) {
	if (!(frm.doc.files || []).length) {
		return false;
	}
	return GENERATE_STATUSES.includes(frm.doc.status) || is_stale(frm);
}

function get_generate_label(frm) {
	return is_stale(frm) ? __("Generate Again") : __("Generate");
}

function is_active(frm) {
	return ACTIVE_STATUSES.includes(frm.doc.status);
}

function is_stale(frm) {
	const age = frappe.datetime.get_minute_diff(
		frappe.datetime.system_datetime(),
		frm.doc.modified
	);
	return is_active(frm) && age >= STALE_AFTER_MINUTES;
}

function has_error_flags(frm) {
	return (frm.doc.review_flags || []).some((row) => row.severity === "error");
}

function has_estimated_weld(frm) {
	const flagged = (frm.doc.review_flags || [])
		.filter((row) => row.code === "WELD_ESTIMATED")
		.map((row) => row.assembly);
	return (frm.doc.assemblies || []).some(
		(row) => flagged.includes(row.drawing_number) && !row.weld_override
	);
}

function confirm_generate(frm) {
	if (!(frm.doc.parts || []).length) {
		call_request_method(frm, "generate");
		return;
	}
	const message = __(
		"Generate re-reads the attached files and rebuilds the assemblies, parts and flags tables. Your overrides are kept and applied again. Continue?"
	);
	frappe.confirm(message, () => call_request_method(frm, "generate"));
}

function confirm_create_quotation(frm) {
	const message = __(
		"This creates or refreshes the draft Quotation. Quotation lines generated from this request are refreshed from it; lines you added yourself are kept. The Quotation stays a draft and is never submitted. Continue?"
	);
	frappe.confirm(message, async () => {
		const name = await call_request_method(frm, "create_quotation");
		if (name) {
			frappe.show_alert({
				message: __("Draft Quotation {0} is ready", [name]),
				indicator: "green",
			});
		}
	});
}

function get_recorded_overrides(frm) {
	const store = parse_json(frm.doc.overrides) || {};
	return { ...(store.welds || {}), ...(store.parts || {}) };
}

function get_stale_override_parts(frm) {
	const flagged = (frm.doc.review_flags || [])
		.filter((row) => row.code === "OVERRIDE_REVISION_CHANGED")
		.map((row) => row.part_number || row.assembly);
	const recorded = get_recorded_overrides(frm);
	return [...new Set(flagged)].filter((name) => name && recorded[name]);
}

function prompt_clear_override(frm) {
	const recorded = get_recorded_overrides(frm);
	const field = {
		fieldname: "part_number",
		fieldtype: "Select",
		label: __("Part or assembly"),
		options: get_stale_override_parts(frm),
		reqd: 1,
		description: __("Forgets the overrides recorded for its earlier revision."),
	};
	frappe.prompt(
		field,
		(values) => {
			const revision = recorded[values.part_number].revision;
			call_request_method(frm, "clear_stored_override", {
				part_number: values.part_number,
				revision,
			});
		},
		__("Clear Old Override"),
		__("Clear")
	);
}

async function call_request_method(frm, method, args = {}) {
	if (frm.is_dirty()) {
		await frm.save();
		if (frm.is_dirty()) {
			return null;
		}
	}
	try {
		const response = await frm.call({ method, doc: frm.doc, args, freeze: true });
		return response.message;
	} catch {
		// Frappe's request handler has already shown the server message.
		return null;
	} finally {
		frm.reload_doc();
	}
}
