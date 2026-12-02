import json

import frappe
from frappe import _

from cad_quote.printing.images import (
	RENDER_ERRORS,
	get_assembly_images,
	get_assembly_sources,
	get_data_uri,
	get_item_image_uris,
)
from cad_quote.quote_request.rows import get_part_input

REQUEST_DOCTYPE = "CAD Quote Request"
ITEM_FIELDS = ["cq_drawing_no", "cq_revision", "cq_thickness", "default_bom"]


def get_cad_quote_lines(doc) -> list[dict]:
	"""Each line of a Quotation with `design` facts when its Item came from a drawing, else `design` None."""
	if not frappe.has_permission(doc.doctype, "read", doc):
		frappe.throw(_("Not permitted to read {0}").format(doc.name), frappe.PermissionError)
	requests = {}
	lines = []
	for row in doc.items:
		item = frappe.db.get_value("Item", row.item_code, ITEM_FIELDS, as_dict=True) or {}
		design = None
		if item.get("cq_drawing_no"):
			request = get_request(requests, row.get("cq_request"))
			design = get_design(row.item_code, item, request)
		lines.append({"row": row, "design": design})
	return lines


def get_cad_drawing_images(item_code: str) -> dict[str, str]:
	"""PNG data URIs (`isometric`, `sheet`) of the drawing previews attached to an Item."""
	if not frappe.has_permission("Item", "read", item_code):
		return {}
	return get_item_image_uris(item_code)


def get_request(requests: dict, name: str | None):
	"""The line's CAD Quote Request, loaded once per print; None when unset or gone."""
	if not name or not frappe.db.exists(REQUEST_DOCTYPE, name):
		return None
	if name not in requests:
		requests[name] = frappe.get_doc(REQUEST_DOCTYPE, name)
	return requests[name]


def get_design(item_code: str, item: dict, request) -> dict:
	drawing_number = item["cq_drawing_no"]
	return {
		"drawing_number": drawing_number,
		"revision": item.get("cq_revision"),
		"material": get_material(request),
		"thickness": format_thickness(get_thicknesses(item, request)),
		"images": get_item_image_uris(item_code) or get_request_images(request, drawing_number),
	}


def get_material(request) -> str | None:
	if not request or not request.rate_card_snapshot:
		return None
	return json.loads(request.rate_card_snapshot).get("material")


def get_thicknesses(item: dict, request) -> list[float]:
	"""Sheet thicknesses of the assembly's parts from the request, else of the BOM's CAD Items."""
	if request:
		parts = [row for row in request.parts if row.assembly == item["cq_drawing_no"]]
		return [get_part_input(row).thickness_mm for row in parts]
	if item.get("cq_thickness"):
		return [item["cq_thickness"]]
	if not item.get("default_bom"):
		return []
	codes = frappe.get_all("BOM Item", {"parent": item["default_bom"]}, pluck="item_code")
	return frappe.get_all("Item", {"name": ["in", codes], "cq_thickness": [">", 0]}, pluck="cq_thickness")


def format_thickness(values: list[float]) -> str | None:
	distinct = sorted({round(value, 2) for value in values if value})
	return " / ".join(f"{value:g}" for value in distinct) + " mm" if distinct else None


def get_request_images(request, drawing_number: str) -> dict[str, str]:
	"""Previews rendered from the request's files (cached, nothing stored) for Items without attachments."""
	if not request:
		return {}
	try:
		images = get_assembly_images(get_assembly_sources(request).get(drawing_number, {}))
	except RENDER_ERRORS:
		return {}
	return {name: get_data_uri(content) for name, content in images.items()}
