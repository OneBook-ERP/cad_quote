import base64
import re
from collections import defaultdict
from pathlib import Path

import frappe
from frappe.core.doctype.file.utils import get_content_hash

from cad_quote.engine.drawing_pdf import DrawingParseError, parse_drawing_pdf
from cad_quote.engine.models import Flag
from cad_quote.engine.preview.checks import PreviewError
from cad_quote.engine.preview.isometric import mesh_to_isometric_png
from cad_quote.engine.preview.palette import to_palette_png
from cad_quote.engine.preview.pdf_png import pdf_page_to_png
from cad_quote.engine.preview.step_mesh import step_to_mesh
from cad_quote.engine.step_reader import StepReadError
from cad_quote.quote_request.files import get_file_doc
from cad_quote.quote_request.rows import get_flag_row

DOCTYPE = "CAD Quote Request"
FLAG_CODE = "PREVIEW_IMAGE_FAILED"
MARKER = "cq_preview"
CACHE_VERSION = "v2"
CACHE_SECONDS = 30 * 24 * 3600
SHEET_SCALE = 2.0
SHEET_COLOURS = 32
IMAGE_SOURCES = {"isometric": "STEP", "sheet": "PDF"}
RENDER_ERRORS = (PreviewError, DrawingParseError, StepReadError, ValueError, OSError)
CLASH_SUFFIX = r"(?:[0-9a-f]{6})?"


def render_preview_images(request) -> dict[str, dict[str, bytes] | None]:
	"""PNG previews of each assembly by item code; an assembly that fails gets None and a warn flag.

	Writes nothing but the flags, so it runs before the Quotation exists.
	"""
	request = frappe.get_doc(DOCTYPE, request.name)
	sources = get_assembly_sources(request)
	images, failed = {}, False
	for row in request.assemblies:
		try:
			images[row.item_code] = get_assembly_images(sources.get(row.drawing_number, {}))
		except RENDER_ERRORS as error:
			message = f"customer print shows no drawing preview: {error}"
			request.append("review_flags", get_flag_row(Flag(FLAG_CODE, "warn", message), row.drawing_number))
			images[row.item_code] = None
			failed = True
	if failed:
		request.save()
	return images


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
	return get_cached(key, lambda: to_palette_png(pdf_page_to_png(path, 0, SHEET_SCALE), SHEET_COLOURS))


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


def attach_quotation_images(quotation_name: str, images: dict[str, dict[str, bytes] | None]):
	"""Attach previews to the Quotation as private, app-marked Files; unchanged content keeps its File.

	A failed render (None) keeps that item's previous Files. Other app-marked Files not rendered this time are removed.
	"""
	files = get_preview_files(quotation_name)
	for item_code, item_images in images.items():
		if item_images is None:
			for name in IMAGE_SOURCES:
				files.pop((item_code, name), None)
			continue
		for name, content in item_images.items():
			attach_image(quotation_name, item_code, name, content, files.pop((item_code, name), []))
	for stale in files.values():
		for file in stale:
			frappe.delete_doc("File", file.name, ignore_permissions=True)


def attach_image(quotation_name: str, item_code: str, name: str, content: bytes, existing: list):
	content_hash = get_content_hash(content)
	kept = next((file for file in existing if file.content_hash == content_hash), None)
	for file in existing:
		if file is not kept:
			frappe.delete_doc("File", file.name, ignore_permissions=True)
	if kept:
		return
	frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{quotation_name}-{item_code}-{name}.png",
			"content": content,
			"is_private": 1,
			"attached_to_doctype": "Quotation",
			"attached_to_name": quotation_name,
			"attached_to_field": MARKER,
		}
	).insert(ignore_permissions=True)


def get_preview_files(quotation_name: str) -> dict[tuple[str, str], list]:
	"""App-marked preview Files of a Quotation by (item code, image name), oldest first."""
	files = frappe.get_all(
		"File",
		{"attached_to_doctype": "Quotation", "attached_to_name": quotation_name, "attached_to_field": MARKER},
		["name", "file_name", "content_hash"],
		order_by="creation",
	)
	pattern = re.compile(
		rf"{re.escape(quotation_name)}-(?P<item>.+)-(?P<image>{'|'.join(IMAGE_SOURCES)}){CLASH_SUFFIX}\.png"
	)
	grouped = defaultdict(list)
	for file in files:
		match = pattern.fullmatch(file.file_name or "")
		if match:
			grouped[(match["item"], match["image"])].append(file)
	return grouped


def get_quotation_image_uris(quotation_name: str) -> dict[str, dict[str, str]]:
	"""PNG data URIs of a Quotation's previews, by item code then image name."""
	uris = defaultdict(dict)
	for (item_code, name), files in get_preview_files(quotation_name).items():
		content = frappe.get_doc("File", files[-1].name).get_content()
		uris[item_code][name] = get_data_uri(content)
	return uris


def get_data_uri(content: bytes) -> str:
	return f"data:image/png;base64,{base64.b64encode(content).decode()}"
