import hashlib
import json

import erpnext
import frappe
from frappe import _
from frappe.model.meta import get_field_precision
from frappe.utils import flt

from cad_quote.builders.items import get_item_code
from cad_quote.engine.costing import cost_part, get_gross_kg
from cad_quote.engine.models import RateCard
from cad_quote.quote_request.rows import get_part_input
from cad_quote.setup.seed import OPERATION_WORKSTATIONS

PART_OPERATIONS = (("Laser Cutting", "laser"), ("Bending", "bending"), ("Deburring", "deburr"))
HASH_DIGITS = 6


class RequestBoms:
	"""BOM specs of a request from its stored rows and its rate card snapshot, never from a re-parse.

	A part BOM has one sheet row: qty is the gross blank in kg (at the BOM qty precision) and rate the
	effective ₹/kg, so qty x rate is the engine material cost (gross x rate - scrap credit). Operation
	minutes are back-computed from the engine cost and the workstation hour rate. Setup, packing,
	overhead and profit stay in the engine.
	"""

	def __init__(self, request):
		self.request = request
		self.card = RateCard(**json.loads(request.rate_card_snapshot))

	def get_part_rows(self, assembly_row) -> list:
		return [row for row in self.request.parts if row.assembly == assembly_row.drawing_number]

	def get_sheet_item_code(self, row) -> str:
		return f"{self.card.material} Sheet {get_part_input(row).thickness_mm:g}mm"

	def get_part_spec(self, row) -> dict:
		part = get_part_input(row)
		cost = cost_part(part, self.card)
		quantity = flt(get_gross_kg(part, self.card), get_field_precision(get_bom_item_field("qty")))
		if quantity <= 0:
			frappe.throw(_("{0}: blank weight rounds to zero kg").format(row.part_number))
		operations = [(operation, getattr(cost, component)) for operation, component in PART_OPERATIONS]
		return {
			"item": get_item_code(row.part_number, row.revision),
			"items": [
				{
					"item_code": self.get_sheet_item_code(row),
					"qty": quantity,
					"rate": round(cost.material / quantity, HASH_DIGITS),
				}
			],
			"operations": get_operation_rows(operations),
			"cost": round(cost.material + cost.laser + cost.bending + cost.deburr, HASH_DIGITS),
		}

	def get_assembly_spec(self, assembly_row, part_specs: list[dict]) -> dict:
		weld = assembly_row.weld_length_mm * self.card.weld_rate_per_mm
		operations = get_operation_rows([("TIG Welding", weld), ("Pickling", self.card.pickling_charge)])
		return {
			"item": get_item_code(assembly_row.drawing_number, assembly_row.revision),
			"items": [
				{
					"item_code": spec["item"],
					"qty": 1,
					"rate": spec["cost"],
					"child_hash": get_content_hash(spec),
				}
				for spec in part_specs
			],
			"operations": operations,
		}


def upsert_bom(request, assembly_row) -> str:
	"""Submitted default BOMs of an assembly and its parts; unchanged content reuses the active BOM.

	Changed content cancels the stale assembly BOM before its part BOMs, then builds parts first.
	"""
	boms = RequestBoms(request)
	part_specs = [boms.get_part_spec(row) for row in boms.get_part_rows(assembly_row)]
	spec = boms.get_assembly_spec(assembly_row, part_specs)
	cancel_stale_boms(spec["item"], get_content_hash(spec))
	for part_spec in part_specs:
		ensure_bom(part_spec, request.name)
	return ensure_bom(spec, request.name)


def cancel_stale_assembly_boms(request):
	"""Cancel every changed assembly BOM first, so a part shared by two assemblies can be replaced."""
	boms = RequestBoms(request)
	for row in request.assemblies:
		part_specs = [boms.get_part_spec(part) for part in boms.get_part_rows(row)]
		spec = boms.get_assembly_spec(row, part_specs)
		cancel_stale_boms(spec["item"], get_content_hash(spec))


def get_missing_sheet_items(request) -> dict[str, str]:
	"""Part number → sheet Item code that does not exist; a thickness is never substituted."""
	boms = RequestBoms(request)
	codes = {row.part_number: boms.get_sheet_item_code(row) for row in request.parts}
	return {part: code for part, code in codes.items() if not frappe.db.exists("Item", code)}


def get_operation_rows(costs: list[tuple[str, float]]) -> list[dict]:
	"""Operations with a cost; ERPNext needs time_in_mins > 0, so a zero cost has no row."""
	rows = []
	for operation, cost in costs:
		if cost <= 0:
			continue
		workstation = OPERATION_WORKSTATIONS[operation]
		hour_rate = flt(frappe.db.get_value("Workstation", workstation, "hour_rate"))
		if hour_rate <= 0:
			frappe.throw(_("Workstation {0} has no hour rate").format(workstation))
		minutes = round(cost / hour_rate * 60, HASH_DIGITS)
		rows.append(
			{
				"operation": operation,
				"workstation": workstation,
				"hour_rate": hour_rate,
				"time_in_mins": minutes,
			}
		)
	return rows


def get_content_hash(spec: dict) -> str:
	return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()


def find_bom(item_code: str, content_hash: str) -> str | None:
	filters = {"item": item_code, "docstatus": 1, "is_active": 1, "cq_content_hash": content_hash}
	return frappe.db.get_value("BOM", filters)


def ensure_bom(spec: dict, request_name: str) -> str:
	content_hash = get_content_hash(spec)
	existing = find_bom(spec["item"], content_hash)
	if existing:
		return existing
	cancel_stale_boms(spec["item"], content_hash)
	return create_bom(spec, content_hash, request_name)


def cancel_stale_boms(item_code: str, content_hash: str):
	"""Cancel this app's active BOMs of the item with other content; BOMs made by hand stay."""
	filters = [
		["item", "=", item_code],
		["docstatus", "=", 1],
		["is_active", "=", 1],
		["cq_content_hash", "is", "set"],
		["cq_content_hash", "!=", content_hash],
	]
	for name in frappe.get_all("BOM", filters=filters, pluck="name"):
		try:
			frappe.get_doc("BOM", name).cancel()
		except frappe.ValidationError as error:
			frappe.throw(
				_("Cannot replace BOM {0} of Item {1}: {2}").format(name, item_code, error),
				frappe.ValidationError,
			)


def create_bom(spec: dict, content_hash: str, request_name: str) -> str:
	company = erpnext.get_default_company()
	if not company:
		frappe.throw(_("Set a default Company before building BOMs"))
	bom = frappe.get_doc(
		{
			"doctype": "BOM",
			"item": spec["item"],
			"company": company,
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
			"quantity": 1,
			"with_operations": 1,
			"is_active": 1,
			"is_default": 1,
			"items": [get_bom_item(row) for row in spec["items"]],
			"operations": spec["operations"],
			"cq_content_hash": content_hash,
			"cq_request": request_name,
		}
	)
	bom.insert()
	bom.submit()
	return bom.name


def get_bom_item(row: dict) -> dict:
	"""A part row of an assembly points at the part BOM with that content."""
	item = {key: value for key, value in row.items() if key != "child_hash"}
	if "child_hash" in row:
		item["bom_no"] = find_bom(row["item_code"], row["child_hash"])
		if not item["bom_no"]:
			frappe.throw(_("No active BOM of {0} with the expected content").format(row["item_code"]))
	return item


def get_bom_item_field(fieldname: str):
	return frappe.get_meta("BOM Item").get_field(fieldname)
