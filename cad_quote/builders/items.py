import hashlib
import json

import frappe
from frappe import _
from frappe.utils import cint

from cad_quote.engine.models import Flag

ASSEMBLY_ITEM_GROUP = "Products"
PART_ITEM_GROUP = "Sub Assemblies"
ROOT_ITEM_GROUP = "All Item Groups"
STOCK_UOM = "Nos"
ITEM_NAME_LENGTH = 140
NAME_LENGTH = 140
BOM_NAME_EXTRA = len("BOM--001")
FORBIDDEN_CHARACTERS = "<>"


def get_item_code(drawing_no: str, revision: str) -> str:
	"""`<drawing_no>-<revision>`; refuses codes Frappe or the BOM name `BOM-<item>-001` cannot hold."""
	drawing_no, revision = (drawing_no or "").strip(), (revision or "").strip()
	if not drawing_no or not revision:
		frappe.throw(
			_("Drawing number and revision are required, got {0!r} and {1!r}").format(drawing_no, revision),
			frappe.ValidationError,
		)
	item_code = f"{drawing_no}-{revision}"
	if any(character in item_code for character in FORBIDDEN_CHARACTERS):
		frappe.throw(
			_("Item code {0} must not contain {1}").format(item_code, FORBIDDEN_CHARACTERS),
			frappe.ValidationError,
		)
	if len(item_code) + BOM_NAME_EXTRA > NAME_LENGTH:
		frappe.throw(_("Item code {0} is too long for a BOM name").format(item_code), frappe.ValidationError)
	return item_code


def upsert_item(
	drawing_no: str,
	revision: str,
	description: str,
	fingerprint: str | None,
	thickness: float | None,
	*,
	is_assembly: bool = False,
	hsn_code: str | None = None,
	customer: str | None = None,
) -> str:
	"""Create the non-stock Item of a drawing revision, or refresh the CAD fields of an existing one.

	A known geometry is never cleared, and the first customer stays recorded.
	"""
	item_code = get_item_code(drawing_no, revision)
	values = {"cq_drawing_no": drawing_no.strip(), "cq_revision": revision.strip(), "cq_thickness": thickness}
	if fingerprint:
		values["cq_geometry_hash"] = fingerprint
	existing_customer = frappe.db.get_value("Item", item_code, "cq_customer")
	if customer and not existing_customer:
		values["cq_customer"] = customer
	if frappe.db.exists("Item", item_code):
		update_item(item_code, values, hsn_code)
	else:
		create_item(item_code, description, values, is_assembly, hsn_code)
	return item_code


def get_assembly_fingerprint(part_rows) -> str:
	"""Geometry of an assembly: hash of its sorted (part number, revision, part geometry) tuples."""
	children = sorted((row.part_number, row.revision, row.geometry_hash or "") for row in part_rows)
	return hashlib.sha256(json.dumps(children).encode()).hexdigest()


def get_identity_flag(item_code: str, fingerprint: str | None, customer: str) -> Flag | None:
	"""Error when an existing Item of this drawing revision has other geometry; warn when another customer's."""
	existing = frappe.db.get_value("Item", item_code, ["cq_geometry_hash", "cq_customer"], as_dict=True)
	if not existing:
		return None
	if existing.cq_geometry_hash and fingerprint and existing.cq_geometry_hash != fingerprint:
		message = (
			f"Item {item_code} already exists with different geometry for the same drawing and revision; "
			"ask the customer for a new revision or review the Item"
		)
		return Flag("ITEM_GEOMETRY_CHANGED", "error", message)
	if existing.cq_customer and existing.cq_customer != customer:
		message = (
			f"Item {item_code} was first built for {existing.cq_customer}; its name and description are "
			"kept and the Quotation line uses this request's description"
		)
		return Flag("ITEM_SHARED_ACROSS_CUSTOMERS", "warn", message)
	return None


def create_item(item_code: str, description: str, values: dict, is_assembly: bool, hsn_code: str | None):
	"""Assemblies are sold; parts are only made for them. Without a code the group's HSN is used."""
	item_group = get_item_group(is_assembly)
	item = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": item_code,
			"item_name": (description or item_code)[:ITEM_NAME_LENGTH],
			"description": description or item_code,
			"item_group": item_group,
			"stock_uom": STOCK_UOM,
			"is_stock_item": 0,
			"is_sales_item": cint(is_assembly),
			"include_item_in_manufacturing": 1,
			**values,
		}
	)
	hsn_code = hsn_code or get_item_group_hsn_code(item_group)
	if hsn_code and item.meta.has_field("gst_hsn_code"):
		item.gst_hsn_code = hsn_code
	item.insert()


def update_item(item_code: str, values: dict, hsn_code: str | None):
	"""Write changed CAD fields and a missing HSN code; user edits such as the description stay."""
	item = frappe.get_doc("Item", item_code)
	if item.is_stock_item:
		frappe.throw(
			_("Item {0} is a stock item; ERPNext would reprice its BOM rows. Make it non-stock.").format(
				item_code
			),
			frappe.ValidationError,
		)
	changed = {
		field: value for field, value in values.items() if (item.get(field) or None) != (value or None)
	}
	if hsn_code and item.meta.has_field("gst_hsn_code") and not item.get("gst_hsn_code"):
		changed["gst_hsn_code"] = hsn_code
	if changed:
		item.update(changed)
		item.save()


def get_item_group(is_assembly: bool) -> str:
	name = ASSEMBLY_ITEM_GROUP if is_assembly else PART_ITEM_GROUP
	return name if frappe.db.exists("Item Group", {"name": name, "is_group": 0}) else ROOT_ITEM_GROUP


def get_item_group_hsn_code(item_group: str) -> str | None:
	"""HSN code India Compliance keeps on an Item Group, if any."""
	if not frappe.get_meta("Item Group").has_field("gst_hsn_code"):
		return None
	return frappe.db.get_value("Item Group", item_group, "gst_hsn_code")


def get_default_hsn_code() -> str:
	return (frappe.db.get_single_value("CAD Quote Settings", "default_hsn_code") or "").strip()


def is_hsn_required() -> bool:
	"""India Compliance refuses sales items without an HSN/SAC code when GST Settings ask for one."""
	if not frappe.db.exists("DocType", "GST Settings"):
		return False
	return bool(cint(frappe.db.get_single_value("GST Settings", "validate_hsn_code")))
