import base64
from collections import defaultdict
from pathlib import Path

import frappe
from frappe import _
from frappe.core.doctype.file.utils import get_content_hash
from frappe.utils import cint

from cad_quote.engine.drawing_pdf import DrawingParseError
from cad_quote.engine.preview.bom import get_bom_preview
from cad_quote.engine.preview.checks import MEGABYTE, PreviewError
from cad_quote.engine.preview.dxf_svg import dxf_to_svg
from cad_quote.engine.preview.pdf_png import get_pdf_page_count, pdf_page_to_png
from cad_quote.engine.preview.step_mesh import step_to_mesh
from cad_quote.engine.step_reader import StepReadError
from cad_quote.quote_request.files import get_file_doc

DOCTYPE = "CAD Quote Request"
CACHE_VERSION = "v1"
CACHE_SECONDS = 7 * 24 * 3600
PRIVATE_CACHE = "private, max-age=600"
MAX_PREVIEW_BYTES = 50 * MEGABYTE
PDF_SCALE = 1.5
BOM_ERRORS = (PreviewError, DrawingParseError, StepReadError, ValueError)


@frappe.whitelist(methods=["GET"])
def get_preview_manifest(request: str) -> dict:
	"""Per assembly: its files, PDF page count, BOM rows matched to STEP solids, and review flags."""
	doc = get_readable_request(request)
	groups = defaultdict(list)
	for row in doc.files:
		groups[row.assembly_key].append(row)
	return {"request": doc.name, "assemblies": [get_assembly_manifest(doc, key, rows) for key, rows in groups.items()]}


@frappe.whitelist(methods=["GET"])
def get_preview(request: str, file_url: str, kind: str, page: int = 0) -> dict:
	"""SVG (DXF), PNG page (PDF) or mesh (STEP) of one listed file; a file that cannot be previewed gives error."""
	doc = get_readable_request(request)
	file_doc = get_listed_file(doc, file_url, kind)
	page = cint(page)
	frappe.local.response_headers["Cache-Control"] = PRIVATE_CACHE
	path = Path(file_doc.get_full_path())
	if path.stat().st_size > MAX_PREVIEW_BYTES:
		size = path.stat().st_size / MEGABYTE
		return {"error": _("{0}: {1:.1f} MB is larger than the preview limit").format(file_doc.file_name, size)}
	key = get_cache_key(kind, get_file_hash(file_doc, path), page)
	return get_cached(key, lambda: build_preview(kind, path, page))


def get_readable_request(name: str):
	doc = frappe.get_doc(DOCTYPE, name)
	if not frappe.has_permission(DOCTYPE, "read", doc):
		frappe.throw(_("Not permitted to read {0}").format(name), frappe.PermissionError)
	return doc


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


def get_file_hash(file_doc, path: Path) -> str:
	return file_doc.content_hash or get_content_hash(path.read_bytes())


def get_cache_key(kind: str, content_hash: str, page: int = 0) -> str:
	return f"cad_quote:preview:{CACHE_VERSION}:{kind}:{content_hash}:{page}"


def get_cached(key: str, build) -> dict:
	"""Cached result, else build and cache it; errors are cached too, as the same content fails the same way."""
	result = frappe.cache.get_value(key)
	if result is None:
		result = build()
		frappe.cache.set_value(key, result, expires_in_sec=CACHE_SECONDS)
	return result


def build_preview(kind: str, path: Path, page: int) -> dict:
	builders = {
		"DXF": lambda: {"data_uri": get_data_uri("image/svg+xml", dxf_to_svg(path).encode())},
		"PDF": lambda: {
			"data_uri": get_data_uri("image/png", pdf_page_to_png(path, page, PDF_SCALE)),
			"page": page,
			"pages": get_pdf_page_count(path),
		},
		"STEP": lambda: {"mesh": step_to_mesh(path)},
	}
	try:
		return builders[kind]()
	except PreviewError as error:
		return {"error": str(error)}


def get_data_uri(media_type: str, content: bytes) -> str:
	return f"data:{media_type};base64,{base64.b64encode(content).decode()}"


def get_assembly_manifest(request, key: str, rows: list) -> dict:
	manifest = {"key": key, "files": {}, "pages": None, "bom": None, "error": None, "flags": []}
	try:
		file_docs = {row.kind: get_file_doc(request, row.file) for row in rows}
	except ValueError as error:
		return {**manifest, "error": str(error)}
	manifest["files"] = {kind: get_file_entry(file_doc) for kind, file_doc in file_docs.items()}
	if "PDF" in file_docs:
		manifest.update(get_drawing_summary(file_docs["PDF"], file_docs.get("STEP")))
	manifest["flags"] = get_assembly_flags(request, manifest["bom"])
	return manifest


def get_file_entry(file_doc) -> dict:
	return {"file_url": file_doc.file_url, "file_name": file_doc.file_name, "file_size": file_doc.file_size}


def get_drawing_summary(pdf_doc, step_doc) -> dict:
	"""Page count and matched BOM, cached by the PDF and STEP content."""
	pdf_path = Path(pdf_doc.get_full_path())
	step_path = Path(step_doc.get_full_path()) if step_doc else None
	hashes = [get_file_hash(pdf_doc, pdf_path), get_file_hash(step_doc, step_path) if step_doc else "none"]
	key = get_cache_key("BOM", ":".join(hashes))
	return get_cached(key, lambda: build_drawing_summary(pdf_path, step_path))


def build_drawing_summary(pdf_path: Path, step_path: Path | None) -> dict:
	try:
		pages = get_pdf_page_count(pdf_path)
	except PreviewError as error:
		return {"error": str(error)}
	try:
		return {"pages": pages, "bom": get_bom_preview(pdf_path, step_path)}
	except BOM_ERRORS as error:
		return {"pages": pages, "error": _("BOM not read: {0}").format(error)}


def get_assembly_flags(request, bom: dict | None) -> list[dict]:
	"""Review flags of the assembly's drawing number."""
	if not bom:
		return []
	return [
		{"code": row.code, "severity": row.severity, "message": row.message, "part_number": row.part_number}
		for row in request.review_flags
		if row.assembly == bom["drawing_number"]
	]
