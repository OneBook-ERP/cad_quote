import base64
from collections import defaultdict
from pathlib import Path

import frappe
from frappe import _
from frappe.utils import cint

from cad_quote.engine.preview.bom import get_drawing_summary
from cad_quote.engine.preview.checks import MEGABYTE, PreviewError, PreviewLimitError
from cad_quote.engine.preview.dxf_svg import dxf_to_svg
from cad_quote.engine.preview.pdf_png import get_pdf_page_count, pdf_page_to_png
from cad_quote.engine.preview.step_mesh import step_to_mesh
from cad_quote.quote_request.files import get_file_doc
from cad_quote.quote_request.preview_cache import (
	get_cache_key,
	get_cached,
	get_cached_value,
	get_file_hash,
	is_not_modified,
)

DOCTYPE = "CAD Quote Request"
MAX_PREVIEW_BYTES = 50 * MEGABYTE
PDF_SCALE = 1.5


@frappe.whitelist(methods=["GET"])
def get_preview_manifest(request: str) -> dict:
	"""Per assembly: its files and, when already cached, its summary; nothing untrusted is parsed here."""
	doc = get_readable_request(request)
	return {
		"request": doc.name,
		"assemblies": [get_assembly_entry(doc, key, rows) for key, rows in get_assembly_rows(doc).items()],
	}


@frappe.whitelist(methods=["GET"])
def get_assembly_summary(request: str, assembly_key: str) -> dict:
	"""PDF page count, BOM rows matched to STEP solids and review flags of one assembly (built once, cached)."""
	doc = get_readable_request(request)
	rows = get_assembly_rows(doc).get(assembly_key)
	if not rows:
		frappe.throw(_("{0} is not an assembly of this request").format(assembly_key))
	files, errors = get_assembly_files(doc, rows)
	error = errors.get("PDF") or errors.get("STEP") or ("PDF" not in files and _("no drawing PDF"))
	if error:
		return {"pages": None, "bom": None, "error": error, "flags": []}
	summary = get_cached(get_summary_key(files), lambda: build_summary(files))
	return add_flags(doc, summary)


@frappe.whitelist(methods=["GET"])
def get_preview(request: str, file_url: str, kind: str, page: int = 0) -> dict | None:
	"""SVG (DXF), PNG page (PDF) or mesh (STEP) of one listed file; a file that cannot be previewed gives error."""
	doc = get_readable_request(request)
	file_doc = get_listed_file(doc, file_url, kind)
	path, error = get_local_path(file_doc)
	if error:
		return {"error": error}
	content_hash = get_file_hash(path)
	page = cint(page) if kind == "PDF" else 0
	pages = None
	if kind == "PDF":
		pages = get_cached(get_cache_key("PAGES", content_hash), lambda: build_page_count(path))
		if "error" in pages:
			return pages
		if not 0 <= page < pages["pages"]:
			frappe.throw(_("{0} has no page {1}").format(file_doc.file_name, page + 1))
	key = get_cache_key(kind, content_hash, page)
	if is_not_modified(key):
		return None
	return get_cached(key, lambda: build_preview(kind, path, page, pages))


def get_readable_request(name: str):
	doc = frappe.get_doc(DOCTYPE, name)
	if not frappe.has_permission(DOCTYPE, "read", doc):
		frappe.throw(_("Not permitted to read {0}").format(name), frappe.PermissionError)
	return doc


def get_assembly_rows(request) -> dict[str, list]:
	groups = defaultdict(list)
	for row in request.files:
		groups[row.assembly_key].append(row)
	return dict(groups)


def get_listed_file(request, file_url: str, kind: str):
	"""The File of a row in the request's Files table whose kind matches; anything else is refused."""
	row = next((row for row in request.files if row.file == file_url), None)
	if row is None:
		frappe.throw(_("{0} is not in this request's Files table").format(file_url))
	if row.kind != kind:
		frappe.throw(_("{0} is a {1} file, not {2}").format(file_url, row.kind, kind))
	try:
		return get_file_doc(request, file_url)
	except ValueError as error:
		frappe.throw(str(error))


def get_local_path(file_doc) -> tuple[Path | None, str | None]:
	"""The file on disk, or why it cannot be previewed: remote, missing or above the size limit."""
	if file_doc.is_remote_file:
		return None, _("{0} is a remote file; only uploaded files are previewed").format(file_doc.file_name)
	path = Path(file_doc.get_full_path())
	if not path.is_file():
		return None, _("{0} is missing on the server").format(file_doc.file_name)
	size = path.stat().st_size
	if size > MAX_PREVIEW_BYTES:
		return None, _("{0}: {1:.1f} MB is larger than the preview limit").format(file_doc.file_name, size / MEGABYTE)
	return path, None


def run_preview(build) -> dict:
	"""Result of a sandboxed preview; time or memory limits are marked `retry` so they are not cached."""
	try:
		return build()
	except PreviewLimitError as error:
		return {"error": str(error), "retry": True}
	except PreviewError as error:
		return {"error": str(error)}


def build_preview(kind: str, path: Path, page: int, pages: dict | None) -> dict:
	builders = {
		"DXF": lambda: {"data_uri": get_data_uri("image/svg+xml", dxf_to_svg(path).encode())},
		"PDF": lambda: {
			"data_uri": get_data_uri("image/png", pdf_page_to_png(path, page, PDF_SCALE)),
			"page": page,
			"pages": pages["pages"],
		},
		"STEP": lambda: {"mesh": step_to_mesh(path)},
	}
	return run_preview(builders[kind])


def build_page_count(path: Path) -> dict:
	return run_preview(lambda: {"pages": get_pdf_page_count(path)})


def get_data_uri(media_type: str, content: bytes) -> str:
	return f"data:{media_type};base64,{base64.b64encode(content).decode()}"


def get_assembly_entry(request, key: str, rows: list) -> dict:
	entry = {"key": key, "files": {}, "summary": None, "error": None}
	files, errors = get_assembly_files(request, rows)
	entry["error"] = next(iter(errors.values()), None)
	entry["files"] = {
		row.kind: {"file_url": row.file, "file_name": Path(row.file).name} for row in rows if row.kind
	}
	if "PDF" in files and not errors.get("STEP"):
		summary = get_cached_value(get_summary_key(files))
		entry["summary"] = add_flags(request, summary) if summary else None
	return entry


def get_assembly_files(request, rows: list) -> tuple[dict, dict]:
	"""Kind to (File, local path) for rows that can be previewed, and kind to the problem for those that cannot."""
	files, errors = {}, {}
	for row in rows:
		try:
			file_doc = get_file_doc(request, row.file)
		except ValueError as error:
			errors[row.kind] = str(error)
			continue
		path, error = get_local_path(file_doc)
		if error:
			errors[row.kind] = error
		else:
			files[row.kind] = (file_doc, path)
	return files, errors


def get_summary_key(files: dict) -> str:
	step_hash = get_file_hash(files["STEP"][1]) if "STEP" in files else "none"
	return get_cache_key("SUMMARY", f"{get_file_hash(files['PDF'][1])}:{step_hash}")


def build_summary(files: dict) -> dict:
	step_path = files["STEP"][1] if "STEP" in files else None
	return run_preview(lambda: get_drawing_summary(files["PDF"][1], step_path))


def add_flags(request, summary: dict) -> dict:
	"""Summary plus the request's review flags of the assembly's drawing number."""
	bom = summary.get("bom")
	flags = [
		{"code": row.code, "severity": row.severity, "message": row.message, "part_number": row.part_number}
		for row in request.review_flags
		if bom and row.assembly == bom["drawing_number"]
	]
	return {"pages": None, "bom": None, "error": None, **summary, "flags": flags}
