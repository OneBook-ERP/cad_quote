import frappe

from cad_quote.cad_quote.doctype.cad_quote_settings.cad_quote_settings import get_default_company

OPERATING_COMPONENT = "CQ Operating Cost"
RAW_MATERIAL_ITEM_GROUP = "Raw Material"
RAW_MATERIAL_UOM = "Kg"

# Placeholder hour rates (₹/h) so ERPNext shows an operating cost; the engine owns price (D1).
WORKSTATION_HOUR_RATES = {
	"CQ Laser": 900.0,
	"CQ Press Brake": 600.0,
	"CQ Deburr": 300.0,
	"CQ TIG Weld": 500.0,
	"CQ Pickling": 400.0,
}

OPERATION_WORKSTATIONS = {
	"Laser Cutting": "CQ Laser",
	"Bending": "CQ Press Brake",
	"Deburring": "CQ Deburr",
	"TIG Welding": "CQ TIG Weld",
	"Pickling": "CQ Pickling",
}

RAW_MATERIAL_ITEMS = ("SS304 Sheet 1.2mm", "SS304 Sheet 1.6mm")

SETTINGS = "CAD Quote Settings"
# Settings field: (tax category, non-RCM title pattern) of the company's GST output template.
TAX_TEMPLATE_DEFAULTS = {
	"in_state_tax_template": ("In-State", "Output GST In-state%"),
	"out_of_state_tax_template": ("Out-State", "Output GST Out-state%"),
}


def execute():
	"""Create the workstations, operations and raw-material items quoting relies on; skips existing ones.

	BOMs using these operations also need Manufacturing Settings → Enable Operations & Job Cards, left to the owner.
	"""
	create_operating_component()
	for workstation, hour_rate in WORKSTATION_HOUR_RATES.items():
		create_workstation(workstation, hour_rate)
	for operation, workstation in OPERATION_WORKSTATIONS.items():
		create_operation(operation, workstation)
	create_raw_material_items()
	fill_tax_templates()


def fill_tax_templates():
	"""Fill blank location-rule tax template settings with the one matching template; never overwrite.

	Skips silently without a default company or without the tax category (no India Compliance).
	"""
	company = get_default_company()
	problems = []
	for fieldname, (category, title) in TAX_TEMPLATE_DEFAULTS.items():
		if not company or not frappe.db.exists("Tax Category", category):
			continue
		if frappe.db.get_single_value(SETTINGS, fieldname):
			continue
		matches = find_tax_templates(company, category, title)
		if len(matches) == 1:
			frappe.db.set_single_value(SETTINGS, fieldname, matches[0])
		else:
			problems.append(
				f"{fieldname}: {len(matches)} templates of {company!r} match {category!r} {title!r}"
			)
	if problems:
		frappe.log_error("CAD Quote seed left tax templates blank", "\n".join(problems))


def find_tax_templates(company: str | None, category: str, title: str) -> list[str]:
	filters = {"company": company, "tax_category": category, "title": ["like", title], "disabled": 0}
	return frappe.get_all("Sales Taxes and Charges Template", filters, pluck="name", order_by="name")


def create_raw_material_items():
	"""Create the sheet items once the setup wizard has made their Item Group and UOM."""
	if not has_raw_material_masters():
		frappe.log_error(
			"CAD Quote seed skipped raw-material items",
			f"Item Group {RAW_MATERIAL_ITEM_GROUP!r} or UOM {RAW_MATERIAL_UOM!r} is missing; "
			"finish the setup wizard and run migrate.",
		)
		return
	for item_code in RAW_MATERIAL_ITEMS:
		create_raw_material_item(item_code)


def has_raw_material_masters() -> bool:
	return bool(
		frappe.db.exists("Item Group", RAW_MATERIAL_ITEM_GROUP) and frappe.db.exists("UOM", RAW_MATERIAL_UOM)
	)


def create_operating_component():
	if frappe.db.exists("Workstation Operating Component", OPERATING_COMPONENT):
		return
	frappe.get_doc(
		{"doctype": "Workstation Operating Component", "component_name": OPERATING_COMPONENT}
	).insert()


def create_workstation(name: str, hour_rate: float):
	if frappe.db.exists("Workstation", name):
		return
	frappe.get_doc(
		{
			"doctype": "Workstation",
			"workstation_name": name,
			"production_capacity": 1,
			"workstation_costs": [{"operating_component": OPERATING_COMPONENT, "operating_cost": hour_rate}],
		}
	).insert()


def create_operation(name: str, workstation: str):
	if frappe.db.exists("Operation", name):
		return
	frappe.get_doc({"doctype": "Operation", "__newname": name, "workstation": workstation}).insert()


def create_raw_material_item(item_code: str):
	if frappe.db.exists("Item", item_code):
		return
	frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": item_code,
			"item_name": item_code,
			"item_group": RAW_MATERIAL_ITEM_GROUP,
			"stock_uom": RAW_MATERIAL_UOM,
			"is_stock_item": 0,
			"is_sales_item": 0,
			"description": item_code,
		}
	).insert()
