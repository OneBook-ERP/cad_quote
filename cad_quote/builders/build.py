from dataclasses import replace

import frappe
from frappe import _

from cad_quote.builders.boms import (
	cancel_stale_assembly_boms,
	get_missing_sheet_items,
	is_operations_enabled,
	upsert_bom,
)
from cad_quote.builders.items import (
	get_assembly_fingerprint,
	get_default_hsn_code,
	get_identity_flag,
	get_item_code,
	get_item_group,
	get_item_group_hsn_code,
	is_hsn_required,
	upsert_item,
)
from cad_quote.engine.models import Flag
from cad_quote.jobs import commit_outside_tests
from cad_quote.quote_request.files import validate_files_unchanged
from cad_quote.quote_request.rows import (
	BUILDER_FLAGS,
	get_error_flag_summary,
	get_flag_row,
	get_part_input,
	get_stale_price_assemblies,
)

DOCTYPE = "CAD Quote Request"


def build_items_and_boms(request) -> dict[str, str]:
	"""Create or reuse the Items and submitted BOMs of a priced request under a row lock.

	Returns part number or drawing number → Item code and writes the codes and BOMs back on the rows.
	Must be the first write of its transaction, and callers must not catch its errors and commit:
	a failure part-way leaves cancelled or new BOMs that only a rollback undoes.
	"""
	request = frappe.get_doc(DOCTYPE, request.name, for_update=True)
	request.set("review_flags", [row for row in request.review_flags if row.code not in BUILDER_FLAGS])
	validate_buildable(request)
	check_sheet_items(request)
	check_item_identity(request)
	item_codes = upsert_items(request, get_hsn_code(request))
	for item_code in sorted(set(item_codes.values())):
		frappe.db.get_value("Item", item_code, "name", for_update=True)
	cancel_stale_assembly_boms(request)
	for row in request.assemblies:
		row.bom_no = upsert_bom(request, row)
	request.save()
	return item_codes


def validate_buildable(request):
	"""Only a priced request without error flags may build Items and BOMs."""
	if request.status != "Ready for Review":
		frappe.throw(
			_("{0} is {1}; only a request Ready for Review can build Items and BOMs.").format(
				request.name, _(request.status)
			),
			frappe.ValidationError,
		)
	validate_files_unchanged(request)
	summary = get_error_flag_summary(request.review_flags)
	if summary:
		frappe.throw(summary, frappe.ValidationError)
	unpriced = [row.drawing_number for row in request.assemblies if not row.unit_price]
	if unpriced or not request.assemblies:
		frappe.throw(
			_("Price every assembly before building Items and BOMs: {0}").format(", ".join(unpriced)),
			frappe.ValidationError,
		)
	validate_current_prices(request)
	validate_operations_enabled()


def validate_operations_enabled():
	"""Generated BOMs have operations, which ERPNext refuses unless Manufacturing Settings enables them."""
	if not is_operations_enabled():
		frappe.throw(
			_(
				"Enable 'Enable Operations & Job Cards' in Manufacturing Settings, then Create Quotation again."
			),
			frappe.ValidationError,
			title=_("Operations Not Enabled"),
		)


def validate_current_prices(request):
	"""Stored prices must be for the request's quantities, or the Quotation would pair new qty with old rates."""
	stale = get_stale_price_assemblies(request.assemblies, request.get_quantities())
	if stale:
		frappe.throw(
			_("Prices of {0} are not for the quantities {1}; click Reprice first.").format(
				", ".join(stale), request.quantities
			),
			frappe.ValidationError,
		)


def check_sheet_items(request):
	"""Refuse a thickness without a raw-material Item; a warn flag points at each part until the next pricing."""
	missing = get_missing_sheet_items(request)
	if not missing:
		return
	assemblies = {row.part_number: row.assembly for row in request.parts}
	for part_number, item_code in missing.items():
		message = f"no raw-material Item {item_code}; create it or correct the thickness"
		flag = Flag("SHEET_ITEM_MISSING", "warn", message, part_number)
		request.append("review_flags", get_flag_row(flag, assemblies[part_number]))
	request.save()
	commit_outside_tests()
	frappe.throw(
		_("Create the raw-material Items {0} or correct the part thickness.").format(
			", ".join(sorted(set(missing.values())))
		),
		frappe.ValidationError,
	)


def check_item_identity(request):
	"""Flag existing Items of another customer; refuse, without overwriting, those with other geometry."""
	seen, errors = set(), []
	for drawing_no, revision, fingerprint, part_number, assembly in get_item_identities(request):
		item_code = get_item_code(drawing_no, revision)
		flag = None if item_code in seen else get_identity_flag(item_code, fingerprint, request.customer)
		seen.add(item_code)
		if flag:
			request.append("review_flags", get_flag_row(replace(flag, part_number=part_number), assembly))
			errors += [f"{flag.code}: {flag.message}"] if flag.severity == "error" else []
	if not errors:
		return
	request.save()
	commit_outside_tests()
	frappe.throw("<br>".join(errors), frappe.ValidationError)


def get_item_identities(request) -> list[tuple]:
	"""(drawing, revision, geometry fingerprint, part number, assembly) of every part and assembly Item."""
	identities = [
		(row.part_number, row.revision, row.geometry_hash or None, row.part_number, row.assembly)
		for row in request.parts
	]
	for row in request.assemblies:
		parts = get_assembly_parts(request, row)
		identities.append(
			(row.drawing_number, row.revision, get_assembly_fingerprint(parts), None, row.drawing_number)
		)
	return identities


def get_assembly_parts(request, assembly_row) -> list:
	return [part for part in request.parts if part.assembly == assembly_row.drawing_number]


def get_hsn_code(request) -> str | None:
	"""The settings HSN code; blank falls back to the assembly Item Group's code, else warns or refuses."""
	code = get_default_hsn_code()
	if code:
		return code
	if get_item_group_hsn_code(get_item_group(is_assembly=True)):
		return None
	if is_hsn_required():
		frappe.throw(
			_(
				"Set Default HSN Code in CAD Quote Settings; GST Settings require an HSN/SAC code on sales items."
			),
			frappe.ValidationError,
		)
	message = "no Default HSN Code in CAD Quote Settings; set the HSN/SAC code on the Items before invoicing"
	request.append("review_flags", get_flag_row(Flag("HSN_MISSING", "warn", message), None))
	return None


def upsert_items(request, hsn_code: str | None) -> dict[str, str]:
	item_codes = {}
	for row in request.parts:
		row.item_code = upsert_item(
			row.part_number,
			row.revision,
			row.description,
			row.geometry_hash or None,
			get_part_input(row).thickness_mm,
			hsn_code=hsn_code,
			customer=request.customer,
		)
		item_codes[row.part_number] = row.item_code
	for row in request.assemblies:
		row.item_code = upsert_item(
			row.drawing_number,
			row.revision,
			row.description,
			get_assembly_fingerprint(get_assembly_parts(request, row)),
			None,
			is_assembly=True,
			hsn_code=hsn_code,
			customer=request.customer,
		)
		item_codes[row.drawing_number] = row.item_code
	return item_codes
