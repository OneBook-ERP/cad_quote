import base64
from collections import defaultdict
from pathlib import Path

import frappe
from frappe.core.doctype.file.utils import get_content_hash

from cad_quote.engine.drawing_pdf import DrawingParseError, parse_drawing_pdf
from cad_quote.engine.models import Flag
from cad_quote.engine.preview.checks import PreviewError
from cad_quote.engine.preview.isometric import mesh_to_isometric_png
from cad_quote.engine.preview.pdf_png import pdf_page_to_png
from cad_quote.engine.preview.step_mesh import step_to_mesh
from cad_quote.engine.step_reader import StepReadError
from cad_quote.quote_request.files import get_file_doc
from cad_quote.quote_request.rows import get_flag_row

DOCTYPE = "CAD Quote Request"
FLAG_CODE = "PREVIEW_IMAGE_FAILED"
CACHE_VERSION = "v1"
CACHE_SECONDS = 30 * 24 * 3600
SHEET_SCALE = 1.0
IMAGE_SOURCES = {"isometric": "STEP", "sheet": "PDF"}
RENDER_ERRORS = (PreviewError, DrawingParseError, StepReadError, ValueError, OSError)


def add_preview_images(request):
	"""Attach each assembly's isometric view and drawing sheet 1 to its Item; a failure only flags.

	Item.image is set only while empty or still one of these previews, so a user's own image stays.
	"""
	request = frappe.get_doc(DOCTYPE, request.name)
	sources = get_assembly_sources(request)
	failed = False
	for row in request.assemblies:
		try:
			images = get_assembly_images(sources.get(row.drawing_number, {}))
		except RENDER_ERRORS as error:
			message = f"customer print shows no drawing preview: {error}"
			request.append("review_flags", get_flag_row(Flag(FLAG_CODE, "warn", message), row.drawing_number))
			failed = True
			continue
		attach_item_images(row.item_code, images)
	if failed:
		request.save()


def get_assembly_sources(request) -> dict[str, dict]:
	"""PDF and STEP File of each assembly, keyed by the drawing number its PDF carries."""
	groups = defaultdict(dict)
	for row in request.files:
		if row.kind in IMAGE_SOURCES.values():
			groups[row.assembly_key][row.kind] = row.file
	sources = {}
	for files in groups.values():
		if "PDF" not in files:
			continue
		try:
			file_docs = {kind: get_file_doc(request, url) for kind, url in files.items()}
			sources[get_drawing_number(file_docs["PDF"])] = file_docs
		except RENDER_ERRORS:
			continue
	return sources


def get_drawing_number(file_doc) -> str:
	"""Drawing number in the title block of a drawing PDF, cached by content."""
	path = Path(file_doc.get_full_path())
	key = get_cache_key("drawing", get_file_hash(file_doc, path))
	return get_cached(key, lambda: parse_drawing_pdf(path).drawing_number)


def get_assembly_images(files: dict) -> dict[str, bytes]:
	"""PNG bytes of each preview whose source file the assembly has; none at all is an error."""
	images = {name: get_image(name, files[kind]) for name, kind in IMAGE_SOURCES.items() if kind in files}
	if not images:
		raise ValueError("no drawing PDF or STEP file of this assembly was found")
	return images


def get_image(name: str, file_doc) -> bytes:
	path = Path(file_doc.get_full_path())
	key = get_cache_key(name, get_file_hash(file_doc, path))
	if name == "isometric":
		return get_cached(key, lambda: mesh_to_isometric_png(step_to_mesh(path)))
	return get_cached(key, lambda: pdf_page_to_png(path, 0, SHEET_SCALE))


def get_file_hash(file_doc, path: Path) -> str:
	return file_doc.content_hash or get_content_hash(path.read_bytes())


def get_cache_key(name: str, content_hash: str) -> str:
	return f"cad_quote:print:{CACHE_VERSION}:{name}:{content_hash}"


def get_cached(key: str, build):
	"""Cached value, else build and cache it; failures are not cached."""
	value = frappe.cache.get_value(key)
	if value is None:
		value = build()
		frappe.cache.set_value(key, value, expires_in_sec=CACHE_SECONDS)
	return value


def attach_item_images(item_code: str, images: dict[str, bytes]):
	urls, replaced = {}, set()
	for name, content in images.items():
		urls[name], removed = attach_image(item_code, name, content)
		replaced.update(removed)
	image = urls.get("isometric") or urls.get("sheet")
	current = frappe.db.get_value("Item", item_code, "image")
	if current != image and (not current or current in replaced):
		frappe.db.set_value("Item", item_code, "image", image)


def attach_image(item_code: str, name: str, content: bytes) -> tuple[str, list[str]]:
	"""File URL of the private preview attached to the Item, reused when its content is unchanged.

	Returns the URL and the URLs of replaced previews.
	"""
	file_name = f"{item_code}-{name}.png"
	existing = get_preview_files(item_code, name)
	content_hash = get_content_hash(content)
	kept = next((file for file in existing if file.content_hash == content_hash), None)
	for file in existing:
		if file is not kept:
			frappe.delete_doc("File", file.name, ignore_permissions=True)
	removed = [file.file_url for file in existing if file is not kept]
	if kept:
		return kept.file_url, removed
	file_doc = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": file_name,
			"content": content,
			"is_private": 1,
			"attached_to_doctype": "Item",
			"attached_to_name": item_code,
		}
	).insert(ignore_permissions=True)
	return file_doc.file_url, removed


def get_preview_files(item_code: str, name: str) -> list:
	return frappe.get_all(
		"File",
		{
			"attached_to_doctype": "Item",
			"attached_to_name": item_code,
			"file_name": ["like", f"{item_code}-{name}%.png"],
		},
		["name", "file_url", "content_hash"],
		order_by="creation",
	)


def get_item_image_uris(item_code: str) -> dict[str, str]:
	"""Data URIs of the preview Files attached to an Item."""
	uris = {}
	for name in IMAGE_SOURCES:
		files = get_preview_files(item_code, name)
		if files:
			content = frappe.get_doc("File", files[-1].name).get_content()
			uris[name] = get_data_uri(content)
	return uris


def get_data_uri(content: bytes) -> str:
	return f"data:image/png;base64,{base64.b64encode(content).decode()}"
