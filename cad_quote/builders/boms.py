import hashlib
import json

import erpnext
import frappe
from frappe import _
from frappe.model.meta import get_field_precision
from frappe.utils import flt

from cad_quote.builders.items import get_item_code
from cad_quote.engine.costing import cost_part, get_gross_kg
from cad_quote.engine.models import Flag, RateCard
from cad_quote.quote_request.rows import get_flag_row, get_part_input
from cad_quote.setup.seed import OPERATION_WORKSTATIONS

OPERATIONS_SETTING = "enable_operations_and_job_cards"

PART_OPERATIONS = (("Laser Cutting", "laser"), ("Bending", "bending"), ("Deburring", "deburr"))
HASH_DIGITS = 6
DOCTYPE = "CAD Quote Request"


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
		self.company = erpnext.get_default_company()
		if not self.company:
			frappe.throw(_("Set a default Company before building BOMs"))
		self.currency = frappe.get_cached_value("Company", self.company, "default_currency")

	def get_header(self, item_code: str) -> dict:
		"""Spec fields every BOM shares; company and currency are hashed too."""
		return {"item": item_code, "company": self.company, "currency": self.currency}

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
			**self.get_header(get_item_code(row.part_number, row.revision)),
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
			**self.get_header(get_item_code(assembly_row.drawing_number, assembly_row.revision)),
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
	cancel_stale_boms(request, spec["item"], get_content_hash(spec))
	for part_spec in part_specs:
		ensure_bom(request, part_spec)
	return ensure_bom(request, spec)


def cancel_stale_assembly_boms(request):
	"""Cancel every changed assembly BOM first, so a part shared by two assemblies can be replaced."""
	boms = RequestBoms(request)
	for row in request.assemblies:
		part_specs = [boms.get_part_spec(part) for part in boms.get_part_rows(row)]
		spec = boms.get_assembly_spec(row, part_specs)
		cancel_stale_boms(request, spec["item"], get_content_hash(spec))


def is_operations_enabled() -> bool:
	"""ERPNext versions without the Manufacturing Settings switch always allow BOM operations."""
	if not frappe.get_meta("Manufacturing Settings").has_field(OPERATIONS_SETTING):
		return True
	return bool(frappe.get_single_value("Manufacturing Settings", OPERATIONS_SETTING))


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


def ensure_bom(request, spec: dict) -> str:
	content_hash = get_content_hash(spec)
	existing = find_bom(spec["item"], content_hash)
	if existing:
		return existing
	cancel_stale_boms(request, spec["item"], content_hash)
	return create_bom(request, spec, content_hash)


def cancel_stale_boms(request, item_code: str, content_hash: str):
	"""Cancel this app's unused active BOMs of the item with other content; hand-made BOMs stay.

	A BOM still used by another BOM, a Work Order, a Sales Order or another request stays active with a
	BOM_KEPT flag; the new BOM becomes the default. Replacing another request's BOM adds BOM_REPLACED.
	"""
	filters = [
		["item", "=", item_code],
		["docstatus", "=", 1],
		["is_active", "=", 1],
		["cq_content_hash", "is", "set"],
		["cq_content_hash", "!=", content_hash],
	]
	for bom in frappe.get_all("BOM", filters=filters, fields=["name", "cq_request"]):
		users = get_bom_users(bom.name, request.name)
		if users:
			message = f"kept BOM {bom.name} of {item_code} active because {', '.join(users)} use it"
			add_flag(request, Flag("BOM_KEPT", "info", message))
			continue
		cancel_bom(bom.name, item_code)
		if bom.cq_request and bom.cq_request != request.name:
			message = f"replaced BOM {bom.name} of {item_code} built by {bom.cq_request}"
			add_flag(request, Flag("BOM_REPLACED", "warn", message))


def get_bom_users(bom_name: str, request_name: str) -> list[str]:
	"""Active BOMs, open Work Orders and Sales Orders, and other requests that use the BOM."""
	parents = frappe.get_all(
		"BOM Item", {"bom_no": bom_name, "parenttype": "BOM", "docstatus": 1}, pluck="parent"
	)
	users = frappe.get_all("BOM", {"name": ["in", parents], "is_active": 1}, pluck="name") if parents else []
	users += frappe.get_all("Work Order", {"bom_no": bom_name, "docstatus": ["<", 2]}, pluck="name")
	users += frappe.get_all(
		"Sales Order Item",
		{"bom_no": bom_name, "parenttype": "Sales Order", "docstatus": ["<", 2]},
		pluck="parent",
	)
	users += frappe.get_all(
		"CAD Quote Assembly",
		{"bom_no": bom_name, "parenttype": DOCTYPE, "parent": ["!=", request_name]},
		pluck="parent",
	)
	return sorted(set(users))


def cancel_bom(bom_name: str, item_code: str):
	try:
		frappe.get_doc("BOM", bom_name).cancel()
	except frappe.ValidationError as error:
		frappe.throw(
			_("Cannot replace BOM {0} of Item {1}: {2}").format(bom_name, item_code, str(error)),
			frappe.ValidationError,
		)


def create_bom(request, spec: dict, content_hash: str) -> str:
	"""Submit the BOM; it becomes the default unless a hand-made BOM already is."""
	manual_default = get_manual_default_bom(spec["item"])
	if manual_default:
		message = f"{spec['item']} keeps its hand-made default BOM {manual_default}"
		add_flag(request, Flag("BOM_NOT_DEFAULT", "warn", message))
	bom = frappe.get_doc(
		{
			"doctype": "BOM",
			"item": spec["item"],
			"company": spec["company"],
			"currency": spec["currency"],
			"quantity": 1,
			"with_operations": 1,
			"is_active": 1,
			"is_default": 0 if manual_default else 1,
			"items": [get_bom_item(row) for row in spec["items"]],
			"operations": spec["operations"],
			"cq_content_hash": content_hash,
			"cq_request": request.name,
		}
	)
	bom.insert()
	bom.submit()
	return bom.name


def get_manual_default_bom(item_code: str) -> str | None:
	filters = [
		["item", "=", item_code],
		["docstatus", "=", 1],
		["is_active", "=", 1],
		["is_default", "=", 1],
		["cq_content_hash", "is", "not set"],
	]
	names = frappe.get_all("BOM", filters=filters, pluck="name", limit=1)
	return names[0] if names else None


def add_flag(request, flag: Flag):
	"""Append a builder flag once per message."""
	if any((row.code, row.message) == (flag.code, flag.message) for row in request.review_flags):
		return
	request.append("review_flags", get_flag_row(flag, None))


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
