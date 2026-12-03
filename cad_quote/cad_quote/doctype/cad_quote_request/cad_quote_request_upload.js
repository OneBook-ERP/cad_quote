(() => {
	const UPLOAD_FILE_TYPES = [".pdf", ".step", ".stp", ".dxf"];
	const KIND_BY_EXTENSION = { ".pdf": "PDF", ".step": "STEP", ".stp": "STEP", ".dxf": "DXF" };
	const SUMMARY_KINDS = ["PDF", "STEP", "DXF"];
	const REQUIRED_KINDS = ["PDF", "STEP"];
	const ACTIVE_STATUSES = ["Queued", "Processing"];
	const DROP_CLASS = "cad-quote-dropping";
	const UPLOADER_CLASS = "cad-quote-uploader";
	const SUMMARY_CLASS = "cad-quote-files-summary";
	const escape = (text) => frappe.utils.escape_html(text);

	frappe.ui.form.on("CAD Quote Request", {
		setup() {
			frappe.dom.set_style(
				`.form-layout.${DROP_CLASS} { outline: 2px dashed var(--outline-blue-4); outline-offset: -4px; }`,
				"cad-quote-upload-style"
			);
		},

		refresh(frm) {
			const can_upload = is_upload_allowed(frm);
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

		validate(frm) {
			if (frm.cad_quote_uploading) {
				frappe.msgprint(__("Files are still uploading; save when the upload finishes."));
				frappe.validated = false;
			}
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

	function is_upload_allowed(frm) {
		return frm.has_perm("write") && !ACTIVE_STATUSES.includes(frm.doc.status);
	}

	function make_uploader(frm, extra_options) {
		return new frappe.ui.FileUploader({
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
			on_success: (file_doc) => file_doc && add_file_row(frm, file_doc),
			...extra_options,
		});
	}

	function mount_upload_area(frm) {
		const $wrapper = frm.fields_dict.upload_area.$wrapper;
		const is_mounted = $wrapper.find(`.${UPLOADER_CLASS}`).length > 0;
		if (frm.cad_quote_uploading) {
			return;
		}
		if (is_mounted && frm.cad_quote_upload_docname === frm.docname) {
			return;
		}
		frm.cad_quote_uploader?.uploader.$?.appContext.app.unmount();
		$wrapper.html(`<div class="${SUMMARY_CLASS} mb-3"></div>
			<div class="${UPLOADER_CLASS} mb-3"></div>`);
		const $uploader = $wrapper.find(`.${UPLOADER_CLASS}`);
		const file_uploader = make_uploader(frm, { wrapper: $uploader });
		frm.cad_quote_uploader = file_uploader;
		frm.cad_quote_upload_docname = frm.docname;
		// Files picked with the browse button upload at once, like dropped ones.
		$uploader.on("change", "input[type=file]", () => run_upload(frm, file_uploader));
	}

	function open_upload_dialog(frm) {
		const file_uploader = make_uploader(frm, { dialog_title: __("Upload CAD Files") });
		file_uploader.dialog.set_primary_action(__("Upload"), () =>
			run_upload(frm, file_uploader)
		);
	}

	function setup_form_drop(frm) {
		if (frm.cad_quote_drop_ready) {
			return;
		}
		frm.cad_quote_drop_ready = true;
		const $layout = $(frm.layout.wrapper);
		// Stopping here keeps Frappe's form-wide drop, which refuses unsaved forms, from also running.
		$layout.on("dragenter dragover", (event) => {
			if (has_files(event) && is_upload_allowed(frm)) {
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
			if (has_files(event) && is_upload_allowed(frm)) {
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
		if (!file_uploader) {
			return;
		}
		// A drop on the upload area itself was already added by the uploader.
		if (!$(event.target).closest(`.${UPLOADER_CLASS}`).length) {
			file_uploader.uploader.add_files(event.originalEvent.dataTransfer.files);
		}
		frm.scroll_to_field("upload_area");
		run_upload(frm, file_uploader);
	}

	async function run_upload(frm, file_uploader) {
		const uploader = file_uploader.uploader;
		if (frm.cad_quote_uploading) {
			frappe.show_alert({
				message: __("An upload is running; add these files again when it finishes"),
				indicator: "orange",
			});
			return;
		}
		uploader.files = uploader.files.filter((file) => !file.request_succeeded);
		if (!uploader.files.length) {
			return;
		}
		frm.cad_quote_uploading = true;
		try {
			await file_uploader.upload_files();
		} catch {
			// The uploader has already shown why a file failed.
		} finally {
			frm.cad_quote_uploading = false;
			finish_upload(frm, file_uploader);
		}
	}

	function add_file_row(frm, file_doc) {
		const urls = (frm.doc.files || []).map((row) => row.file);
		if (urls.includes(file_doc.file_url)) {
			frappe.show_alert({
				message: __("{0} is already in the Files table", [escape(file_doc.file_name)]),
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
		const missed = file_uploader.uploader.files
			.filter((file) => !file.request_succeeded)
			.map((file) => escape(file.name));
		file_uploader.uploader.files = [];
		file_uploader.dialog?.hide();
		show_files_summary(frm);
		if (missed.length) {
			const added = frm.is_dirty() ? ` ${__("Rows of the uploaded files were added.")}` : "";
			const message = __("These files were not uploaded; add them again: {0}", [
				missed.join(", "),
			]);
			frappe.msgprint(message + added, __("Upload Incomplete"));
		}
		if (frm.is_new()) {
			frappe.show_alert({
				message: __("Files added; save the request to read their kinds and assembly keys"),
				indicator: "blue",
			});
		} else if (frm.is_dirty()) {
			frm.save();
		}
		// Saving was refused during the upload, so a docname change is picked up only now.
		mount_upload_area(frm);
	}

	function show_files_summary(frm) {
		const $summary = frm.fields_dict.upload_area.$wrapper.find(`.${SUMMARY_CLASS}`);
		const rows = (frm.doc.files || []).filter((row) => row.file);
		const changed = get_files_changed_alert(frm);
		if (!rows.length) {
			$summary.html(changed);
			return;
		}
		const assemblies = get_assembly_kinds(rows);
		const warnings = Object.entries(assemblies).flatMap(([key, kinds]) =>
			REQUIRED_KINDS.filter((kind) => !kinds.includes(kind)).map((kind) =>
				__("{0} has no {1}", [key, kind])
			)
		);
		const badges = warnings
			.map((text) => `<span class="es-badge ml-2" data-theme="amber">${escape(text)}</span>`)
			.join("");
		const theme = warnings.length ? ' data-theme="yellow"' : "";
		const headline = escape(get_summary_text(rows, assemblies));
		$summary.html(`${changed}<div class="es-alert" data-variant="outline"${theme} role="status">
			<span class="es-alert__title">${headline}${badges}</span></div>`);
	}

	function get_files_changed_alert(frm) {
		if (!frm.doc.__onload?.files_changed) {
			return "";
		}
		const message = __("Files changed since the last Generate; click Generate again.");
		return `<div class="es-alert mb-2" data-theme="red" role="alert">
			<span class="es-alert__title">${escape(message)}</span></div>`;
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
})();
