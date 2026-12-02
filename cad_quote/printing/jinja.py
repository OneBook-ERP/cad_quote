import frappe
from frappe.www.printview import validate_print_permission

from cad_quote.builders.rendering import format_thickness
from cad_quote.printing.images import get_quotation_image_uris

ITEM_FIELDS = ["cq_drawing_no", "cq_revision", "cq_thickness", "default_bom"]


def get_cad_quote_lines(doc) -> list[dict]:
	"""Each Quotation line with `design` facts when its Item came from a drawing, else `design` None.

	Reads only the Quotation, its app-marked preview Files and the Items, under the print view's permission rules.
	"""
	validate_print_permission(doc)
	images = get_quotation_image_uris(doc.name)
	lines = []
	for row in doc.items:
		item = frappe.db.get_value("Item", row.item_code, ITEM_FIELDS, as_dict=True) or {}
		design = get_design(row, item, images.get(row.item_code, {})) if item.get("cq_drawing_no") else None
		lines.append({"row": row, "design": design})
	return lines


def get_cad_drawing_images(doc, item_code: str) -> dict[str, str]:
	"""PNG data URIs (`isometric`, `sheet`) of one Item's previews on a Quotation."""
	validate_print_permission(doc)
	return get_quotation_image_uris(doc.name).get(item_code, {})


def get_design(row, item: dict, images: dict[str, str]) -> dict:
	return {
		"drawing_number": item["cq_drawing_no"],
		"revision": item.get("cq_revision"),
		"material": row.get("cq_material"),
		"thickness": row.get("cq_thickness") or format_thickness(get_bom_thicknesses(item)),
		"images": images,
	}


def get_bom_thicknesses(item: dict) -> list[float]:
	"""Sheet thickness of a part Item, else of the CAD Items in its default BOM."""
	if item.get("cq_thickness"):
		return [item["cq_thickness"]]
	if not item.get("default_bom"):
		return []
	codes = frappe.get_all("BOM Item", {"parent": item["default_bom"]}, pluck="item_code")
	return frappe.get_all("Item", {"name": ["in", codes], "cq_thickness": [">", 0]}, pluck="cq_thickness")
