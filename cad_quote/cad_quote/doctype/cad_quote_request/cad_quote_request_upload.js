const UPLOAD_FILE_TYPES = [".pdf", ".step", ".stp", ".dxf"];
const KIND_BY_EXTENSION = { ".pdf": "PDF", ".step": "STEP", ".stp": "STEP", ".dxf": "DXF" };
const SUMMARY_KINDS = ["PDF", "STEP", "DXF"];
const REQUIRED_KINDS = ["PDF", "STEP"];
const DROP_CLASS = "cad-quote-dropping";
const UPLOADER_SELECTOR = ".cad-quote-uploader";
const SUMMARY_SELECTOR = ".cad-quote-files-summary";

frappe.ui.form.on("CAD Quote Request", {
	setup() {
		frappe.dom.set_style(
			`.form-layout.${DROP_CLASS} { outline: 2px dashed var(--outline-blue-4); outline-offset: -4px; }`,
			"cad-quote-upload-style"
		);
	},

	refresh(frm) {
		const can_upload = frm.has_perm("write");
		frm.toggle_display("upload_area", can_upload);
		if (!can_upload) {
			return;
		}
		setup_form_drop(frm);
		mount_upload_area(frm);
		show_files_summary(frm);
		const button_type = (frm.doc.files || []).length ? "default" : "primary";
		frm.add_custom_button(
			__("Upload Files"),
			() => open_upload_dialog(frm),
			null,
			button_type
		);
	},
});

frappe.ui.form.on("CAD Quote File", {
	file(frm) {
		show_files_summary(frm);
	},

	files_remove(frm) {
		show_files_summary(frm);
	},
});

function get_uploader_options(frm, get_uploader) {
	return {
		doctype: frm.doctype,
		docname: frm.docname,
		folder: "Home/Attachments",
		allow_multiple: true,
		make_attachments_public: false,
		allow_toggle_private: false,
		disable_file_browser: true,
		allow_web_link: false,
		allow_take_photo: false,
		allow_google_drive: false,
		restrictions: { allowed_file_types: UPLOAD_FILE_TYPES },
		upload_notes: __("Drop PDF, STEP and DXF files here or browse"),
		on_success: (file_doc) => on_file_uploaded(frm, get_uploader(), file_doc),
	};
}

function mount_upload_area(frm) {
	const $wrapper = frm.fields_dict.upload_area.$wrapper;
	if (frm.cad_quote_upload_docname === frm.docname && $wrapper.find(UPLOADER_SELECTOR).length) {
		return;
	}
	$wrapper.html(`<div class="${SUMMARY_SELECTOR.slice(1)} mb-3"></div>
		<div class="${UPLOADER_SELECTOR.slice(1)} mb-3"></div>`);
	frm.cad_quote_uploader = new frappe.ui.FileUploader({
		...get_uploader_options(frm, () => frm.cad_quote_uploader),
		wrapper: $wrapper.find(UPLOADER_SELECTOR),
	});
	frm.cad_quote_upload_docname = frm.docname;
}

function open_upload_dialog(frm) {
	const uploader = new frappe.ui.FileUploader({
		...get_uploader_options(frm, () => uploader),
		dialog_title: __("Upload CAD Files"),
	});
}

function setup_form_drop(frm) {
	if (frm.cad_quote_drop_ready) {
		return;
	}
	frm.cad_quote_drop_ready = true;
	const $layout = $(frm.layout.wrapper);
	// Stopping here keeps Frappe's form-wide drop, which refuses unsaved forms, from also running.
	$layout.on("dragenter dragover", (event) => {
		if (has_files(event)) {
			event.preventDefault();
			event.stopPropagation();
			$layout.addClass(DROP_CLASS);
		}
	});
	$layout.on("dragleave", (event) => {
		if (!$layout[0].contains(event.originalEvent.relatedTarget)) {
			$layout.removeClass(DROP_CLASS);
		}
	});
	$layout.on("drop", (event) => {
		$layout.removeClass(DROP_CLASS);
		if (has_files(event)) {
			event.preventDefault();
			event.stopPropagation();
			upload_dropped_files(frm, event);
		}
	});
}

function has_files(event) {
	const transfer = event.originalEvent && event.originalEvent.dataTransfer;
	return Boolean(transfer && Array.from(transfer.types || []).includes("Files"));
}

function upload_dropped_files(frm, event) {
	const file_uploader = frm.cad_quote_uploader;
	if (!file_uploader || !frm.has_perm("write")) {
		return;
	}
	// A drop on the upload area itself was already added by the uploader.
	if (!$(event.target).closest(UPLOADER_SELECTOR).length) {
		file_uploader.uploader.add_files(event.originalEvent.dataTransfer.files);
	}
	if (file_uploader.uploader.files.length) {
		frm.scroll_to_field("upload_area");
		file_uploader.upload_files().catch(() => null);
	}
}

function on_file_uploaded(frm, file_uploader, file_doc) {
	if (file_doc) {
		add_file_row(frm, file_doc);
	}
	const files = file_uploader.uploader.files;
	if (files.every((file) => file.request_succeeded || file.failed)) {
		finish_upload(frm, file_uploader);
	}
}

function add_file_row(frm, file_doc) {
	const urls = (frm.doc.files || []).map((row) => row.file);
	if (urls.includes(file_doc.file_url)) {
		frappe.show_alert({
			message: __("{0} is already in the Files table", [
				frappe.utils.escape_html(file_doc.file_name),
			]),
			indicator: "orange",
		});
		return;
	}
	frm.add_child("files", { file: file_doc.file_url });
	frm.refresh_field("files");
	if (!frm.is_new()) {
		frm.attachments?.update_attachment(file_doc);
	}
}

function finish_upload(frm, file_uploader) {
	show_files_summary(frm);
	if (file_uploader === frm.cad_quote_uploader) {
		// Remount after the uploader's own success handler has finished.
		setTimeout(() => {
			frm.cad_quote_upload_docname = null;
			mount_upload_area(frm);
			show_files_summary(frm);
		});
	}
	if (frm.is_new()) {
		frappe.show_alert({
			message: __("Files added; save the request to read their kinds and assembly keys"),
			indicator: "blue",
		});
		return;
	}
	if (frm.is_dirty()) {
		frm.save();
	}
}

function show_files_summary(frm) {
	const $summary = frm.fields_dict.upload_area.$wrapper.find(SUMMARY_SELECTOR);
	const rows = (frm.doc.files || []).filter((row) => row.file);
	if (!rows.length) {
		$summary.empty();
		return;
	}
	const assemblies = get_assembly_kinds(rows);
	const warnings = Object.entries(assemblies).flatMap(([key, kinds]) =>
		REQUIRED_KINDS.filter((kind) => !kinds.includes(kind)).map((kind) =>
			__("{0} has no {1}", [key, kind])
		)
	);
	const badges = warnings
		.map(
			(text) =>
				`<span class="es-badge ml-2" data-theme="amber">${frappe.utils.escape_html(
					text
				)}</span>`
		)
		.join("");
	const theme = warnings.length ? ' data-theme="yellow"' : "";
	const headline = frappe.utils.escape_html(get_summary_text(rows, assemblies));
	$summary.html(`<div class="es-alert flex-wrap" data-variant="outline"${theme} role="status">
		<span class="es-alert__title">${headline}${badges}</span></div>`);
}

function get_summary_text(rows, assemblies) {
	const kinds = rows.map((row) => get_row_kind(row));
	const kind_counts = SUMMARY_KINDS.map(
		(kind) => `${kinds.filter((value) => value === kind).length} ${kind}`
	);
	const assembly_count = Object.keys(assemblies).length;
	return [
		rows.length === 1 ? __("1 file") : __("{0} files", [rows.length]),
		assembly_count === 1 ? __("1 assembly") : __("{0} assemblies", [assembly_count]),
		...kind_counts,
	].join(" · ");
}

function get_assembly_kinds(rows) {
	const assemblies = {};
	for (const row of rows) {
		const key = row.assembly_key || get_file_stem(row.file);
		assemblies[key] = (assemblies[key] || []).concat(get_row_kind(row));
	}
	return assemblies;
}

function get_row_kind(row) {
	return row.kind || KIND_BY_EXTENSION[get_extension(row.file)] || "";
}

function get_extension(file_url) {
	const match = /\.[^./]+$/.exec(file_url || "");
	return match ? match[0].toLowerCase() : "";
}

function get_file_stem(file_url) {
	const name = decodeURIComponent((file_url || "").split("/").pop());
	return name.replace(/\.[^.]+$/, "");
}
