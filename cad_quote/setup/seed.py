import frappe

OPERATING_COMPONENT = "CQ Operating Cost"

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


def execute():
	"""Create the workstations, operations and raw-material items quoting relies on; skips existing ones."""
	create_operating_component()
	for workstation, hour_rate in WORKSTATION_HOUR_RATES.items():
		create_workstation(workstation, hour_rate)
	for operation, workstation in OPERATION_WORKSTATIONS.items():
		create_operation(operation, workstation)
	for item_code in RAW_MATERIAL_ITEMS:
		create_raw_material_item(item_code)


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
			"item_group": "Raw Material",
			"stock_uom": "Kg",
			"is_stock_item": 0,
			"is_sales_item": 0,
			"description": item_code,
		}
	).insert()
