function call_get(method, args) {
	return new Promise((resolve, reject) => {
		frappe.call({
			method,
			args,
			type: "GET",
			callback: (response) => resolve(response.message),
			// Frappe has already shown the server message.
			error: () => reject(new Error(__("The server refused the preview"))),
		});
	});
}

export function get_manifest(request) {
	return call_get("cad_quote.quote_request.preview.get_preview_manifest", { request });
}

export function get_preview(request, file_url, kind, page = 0) {
	return call_get("cad_quote.quote_request.preview.get_preview", {
		request,
		file_url,
		kind,
		page,
	});
}

export function get_assembly_summary(request, assembly_key) {
	return call_get("cad_quote.quote_request.preview.get_assembly_summary", {
		request,
		assembly_key,
	});
}
