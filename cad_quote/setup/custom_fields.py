import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

MODULE = "CAD Quote"
CUSTOM_FIELDS = {
	"Item": [
		{
			"fieldname": "cq_section",
			"fieldtype": "Section Break",
			"label": "CAD Quote",
			"insert_after": "opening_stock",
			"collapsible": 1,
		},
		{
			"fieldname": "cq_drawing_no",
			"fieldtype": "Data",
			"label": "Drawing No",
			"insert_after": "cq_section",
			"search_index": 1,
		},
		{
			"fieldname": "cq_revision",
			"fieldtype": "Data",
			"label": "Revision",
			"insert_after": "cq_drawing_no",
		},
		{"fieldname": "cq_column", "fieldtype": "Column Break", "insert_after": "cq_revision"},
		{
			"fieldname": "cq_geometry_hash",
			"fieldtype": "Data",
			"label": "Geometry Hash",
			"insert_after": "cq_column",
			"read_only": 1,
			"search_index": 1,
		},
		{
			"fieldname": "cq_thickness",
			"fieldtype": "Float",
			"label": "Thickness (mm)",
			"insert_after": "cq_geometry_hash",
		},
		{
			"fieldname": "cq_customer",
			"fieldtype": "Link",
			"label": "First Customer",
			"options": "Customer",
			"insert_after": "cq_thickness",
			"read_only": 1,
			"no_copy": 1,
		},
	],
	"BOM": [
		{
			"fieldname": "cq_content_hash",
			"fieldtype": "Data",
			"label": "CAD Quote Content Hash",
			"insert_after": "uom",
			"read_only": 1,
			"no_copy": 1,
			"search_index": 1,
		},
		{
			"fieldname": "cq_request",
			"fieldtype": "Link",
			"label": "CAD Quote Request",
			"options": "CAD Quote Request",
			"insert_after": "cq_content_hash",
			"read_only": 1,
			"no_copy": 1,
		},
	],
	"Quotation": [
		{
			"fieldname": "cq_tier_table",
			"fieldtype": "Text Editor",
			"label": "Quantity Breaks",
			"insert_after": "items",
			"read_only": 1,
			"print_hide_if_no_value": 1,
		},
	],
	"Quotation Item": [
		{
			"fieldname": "cq_review_flags",
			"fieldtype": "Small Text",
			"label": "CAD Review Flags",
			"insert_after": "description",
			"read_only": 1,
			"print_hide": 1,
		},
		{
			"fieldname": "cq_request",
			"fieldtype": "Link",
			"label": "CAD Quote Request",
			"options": "CAD Quote Request",
			"insert_after": "cq_review_flags",
			"read_only": 1,
			"print_hide": 1,
			"search_index": 1,
		},
		{
			"fieldname": "cq_material",
			"fieldtype": "Data",
			"label": "Material",
			"insert_after": "cq_request",
			"read_only": 1,
			"print_hide": 1,
		},
		{
			"fieldname": "cq_thickness",
			"fieldtype": "Data",
			"label": "Sheet Thickness",
			"insert_after": "cq_material",
			"read_only": 1,
			"print_hide": 1,
		},
	],
}


def create_cad_quote_custom_fields():
	"""Create or update the app's custom fields; Link fields wait until their target DocType exists."""
	create_custom_fields(get_ready_custom_fields(), update=True)


def get_ready_custom_fields() -> dict[str, list[dict]]:
	"""Fields owned by the CAD Quote module, so uninstalling the app removes them."""
	return {
		doctype: [{**field, "module": MODULE} for field in custom_fields if is_link_target_ready(field)]
		for doctype, custom_fields in CUSTOM_FIELDS.items()
	}


def is_link_target_ready(field: dict) -> bool:
	return field["fieldtype"] != "Link" or bool(frappe.db.exists("DocType", field["options"]))
