import frappe
from frappe import _
from frappe.utils import cint

ASSEMBLY_ITEM_GROUP = "Products"
PART_ITEM_GROUP = "Sub Assemblies"
ROOT_ITEM_GROUP = "All Item Groups"
STOCK_UOM = "Nos"
ITEM_NAME_LENGTH = 140


def get_item_code(drawing_no: str, revision: str) -> str:
	return f"{drawing_no}-{revision}"


def upsert_item(
	drawing_no: str,
	revision: str,
	description: str,
	fingerprint: str | None,
	thickness: float | None,
	*,
	is_assembly: bool = False,
	hsn_code: str | None = None,
) -> str:
	"""Create the non-stock Item of a drawing revision, or refresh the CAD fields of an existing one."""
	item_code = get_item_code(drawing_no, revision)
	values = {
		"cq_drawing_no": drawing_no,
		"cq_revision": revision,
		"cq_geometry_hash": fingerprint,
		"cq_thickness": thickness,
	}
	if frappe.db.exists("Item", item_code):
		update_item(item_code, values, hsn_code)
	else:
		create_item(item_code, description, values, is_assembly, hsn_code)
	return item_code


def create_item(item_code: str, description: str, values: dict, is_assembly: bool, hsn_code: str | None):
	"""Assemblies are sold; parts are only made for them."""
	item = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": item_code,
			"item_name": (description or item_code)[:ITEM_NAME_LENGTH],
			"description": description or item_code,
			"item_group": get_item_group(is_assembly),
			"stock_uom": STOCK_UOM,
			"is_stock_item": 0,
			"is_sales_item": cint(is_assembly),
			"include_item_in_manufacturing": 1,
			**values,
		}
	)
	if hsn_code:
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
	if hsn_code and not item.get("gst_hsn_code"):
		changed["gst_hsn_code"] = hsn_code
	if changed:
		item.update(changed)
		item.save()


def get_item_group(is_assembly: bool) -> str:
	name = ASSEMBLY_ITEM_GROUP if is_assembly else PART_ITEM_GROUP
	return name if frappe.db.exists("Item Group", {"name": name, "is_group": 0}) else ROOT_ITEM_GROUP


def get_default_hsn_code() -> str:
	return (frappe.db.get_single_value("CAD Quote Settings", "default_hsn_code") or "").strip()


def is_hsn_required() -> bool:
	"""India Compliance refuses sales items without an HSN/SAC code when GST Settings ask for one."""
	if not frappe.db.exists("DocType", "GST Settings"):
		return False
	return bool(cint(frappe.db.get_single_value("GST Settings", "validate_hsn_code")))
