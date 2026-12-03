import erpnext
import frappe
from frappe import _
from frappe.contacts.doctype.address.address import get_address_display
from frappe.utils import add_days, cint, getdate, today

from cad_quote.builders.build import build_items_and_boms, validate_buildable, validate_current_prices
from cad_quote.builders.drafts import find_draft_quotation
from cad_quote.builders.rendering import get_flag_text, get_material, get_thickness_text, get_tier_table
from cad_quote.builders.revisions import get_previous_revision_flag
from cad_quote.builders.taxes import get_tax_decision
from cad_quote.engine.models import Flag
from cad_quote.printing.images import attach_quotation_images, render_preview_images
from cad_quote.quote_request.files import validate_files_unchanged
from cad_quote.quote_request.rows import QUOTATION_FLAGS, get_flag_row

DOCTYPE = "CAD Quote Request"
FALLBACK_PRICE_LIST = "Standard Selling"
UOM = "Nos"
ITEM_NAME_LENGTH = 140
REQUIRED_PERMISSIONS = (
	("Quotation", "create"),
	("Quotation", "write"),
	("Item", "create"),
	("Item", "write"),
	("BOM", "create"),
	("BOM", "submit"),
)
PARTY_FIELDS = (
	"customer_address",
	"address_display",
	"shipping_address_name",
	"shipping_address",
	"contact_person",
	"contact_display",
	"contact_email",
	"contact_mobile",
)


def create_quotation(request) -> str:
	"""Gate, build Items, BOMs and drawing previews, then create or refresh the draft Quotation, in one transaction.

	Lock order: request row, Quotation lookup, Items, BOMs. The request row lock comes first and
	serialises clicks on one request. Errors propagate so Frappe rolls everything back; nothing commits.
	"""
	for doctype, permission in REQUIRED_PERMISSIONS:
		if not frappe.has_permission(doctype, permission):
			frappe.throw(
				_("You need {0} permission on {1} to create a Quotation from this request.").format(
					_(permission), _(doctype)
				),
				frappe.PermissionError,
			)
	request = frappe.get_doc(DOCTYPE, request.name, for_update=True)
	request.check_permission("write")
	validate_buildable(request)
	find_draft_quotation(request)
	build_items_and_boms(request)
	images = render_preview_images(request)
	name = upsert_quotation(request)
	attach_quotation_images(name, images)
	return name


def upsert_quotation(request) -> str:
	"""The request's one draft Quotation, created or refreshed from the built rows; never submitted.

	Lines whose cq_request is this request are owned: their qty, rate, price list rate, UOM and flags are
	overwritten (discounts and margins cleared); lines of gone assemblies are removed. Other lines, the
	terms and the remaining header fields are left as the user set them. Writes the quotation back-link
	and the tax and PREVIOUS_REVISION_QUOTED flags on the request.
	"""
	request = frappe.get_doc(DOCTYPE, request.name, for_update=True)
	validate_quotable(request)
	name = find_draft_quotation(request)
	request.set("review_flags", [row for row in request.review_flags if row.code not in QUOTATION_FLAGS])
	add_previous_revision_flags(request, name)
	quotation = frappe.get_doc("Quotation", name) if name else frappe.new_doc("Quotation")
	set_quotation_header(quotation, request)
	set_quotation_items(quotation, request)
	set_quotation_taxes(quotation, request)
	quotation.cq_tier_table = get_tier_table(request.assemblies)
	save_quotation(quotation, request)
	request.quotation = quotation.name
	request.save()
	return quotation.name


def validate_quotable(request):
	validate_files_unchanged(request)
	unbuilt = [
		row.drawing_number for row in request.assemblies if not row.item_code or not row.quoted_unit_price
	]
	if unbuilt or not request.assemblies:
		frappe.throw(
			_("Build Items and price every assembly before quoting: {0}").format(", ".join(unbuilt)),
			frappe.ValidationError,
		)
	validate_current_prices(request)


def add_previous_revision_flags(request, quotation_name: str | None):
	for row in request.assemblies:
		flag = get_previous_revision_flag(row, quotation_name)
		if flag:
			request.append("review_flags", get_flag_row(flag, row.drawing_number))


def set_quotation_header(quotation, request):
	company = erpnext.get_default_company()
	if not company:
		frappe.throw(_("Set a default Company before creating Quotations"))
	if quotation.party_name and quotation.party_name != request.customer:
		quotation.update(dict.fromkeys(PARTY_FIELDS))
	if quotation.transaction_date and getdate(quotation.transaction_date) != getdate(today()):
		quotation.set("payment_schedule", [])
	quotation.update(
		{
			"quotation_to": "Customer",
			"party_name": request.customer,
			"company": company,
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
			"selling_price_list": get_selling_price_list(),
			"transaction_date": today(),
			"order_type": "Sales",
			"ignore_pricing_rule": 1,
		}
	)
	if request.opportunity:
		quotation.opportunity = request.opportunity
	set_valid_till(quotation)


def get_selling_price_list() -> str:
	"""Selling Settings' default list, else Standard Selling; it must be an enabled selling list."""
	for name in (frappe.db.get_single_value("Selling Settings", "selling_price_list"), FALLBACK_PRICE_LIST):
		if name and frappe.db.get_value("Price List", {"name": name, "selling": 1, "enabled": 1}):
			return name
	frappe.throw(_("Set an enabled selling Price List in Selling Settings"))


def set_valid_till(quotation):
	"""Keep a valid_till on or after the new date, else recompute it as ERPNext does for a new Quotation."""
	if quotation.valid_till and getdate(quotation.valid_till) >= getdate(quotation.transaction_date):
		return
	days = get_validity_days()
	quotation.valid_till = add_days(quotation.transaction_date, days) if days > 0 else None


def get_validity_days() -> int:
	return cint(frappe.db.get_single_value("CRM Settings", "default_valid_till"))


def set_quotation_items(quotation, request):
	"""Refresh owned lines in place by item code, append new assemblies, drop owned lines of gone ones."""
	wanted = {row.item_code for row in request.assemblies}
	owned = {line.item_code: line for line in quotation.items if line.cq_request == request.name}
	kept = [line for line in quotation.items if line.cq_request != request.name or line.item_code in wanted]
	quotation.set("items", kept)
	quantity = request.get_quantities()[0]
	material = get_material(request)
	for row in request.assemblies:
		line = owned.get(row.item_code)
		if line is None:
			line = quotation.append("items", {})
		flags = [flag for flag in request.review_flags if flag.assembly == row.drawing_number]
		line.update(
			{
				"item_code": row.item_code,
				"item_name": (row.description or row.item_code)[:ITEM_NAME_LENGTH],
				"description": row.description or row.item_code,
				"qty": quantity,
				"uom": UOM,
				"conversion_factor": 1,
				"rate": row.quoted_unit_price,
				"price_list_rate": row.quoted_unit_price,
				"discount_percentage": 0,
				"discount_amount": 0,
				"margin_type": None,
				"margin_rate_or_amount": 0,
				"cq_material": material,
				"cq_thickness": get_thickness_text(request, row.drawing_number),
				"cq_review_flags": get_flag_text(flags),
				"cq_request": request.name,
			}
		)
	for index, line in enumerate(quotation.items, 1):
		line.idx = index


def set_quotation_taxes(quotation, request):
	"""Taxes from the CAD Quote tax rule; without a template, existing taxes stay and a warn flag says why.

	A new template replaces the tax rows; an unchanged one keeps rows the user edited. place_of_supply is
	left to India Compliance, which sets it only while blank, so on a registered company's re-run with a
	changed address it can be stale; correcting it is the owner's call.
	"""
	decision = get_tax_decision(quotation.company, request.customer, quotation.get("shipping_address_name"))
	if not decision.template:
		result = "existing taxes left unchanged" if quotation.taxes else "no taxes were added by CAD Quote"
		flag = Flag(decision.flag_code, "warn", f"{decision.reason}; {result}")
		request.append("review_flags", get_flag_row(flag, None))
		return
	set_party_addresses(quotation, decision)
	if quotation.taxes_and_charges == decision.template and quotation.taxes:
		return
	quotation.taxes_and_charges = decision.template
	quotation.set("taxes", [])
	quotation.append_taxes_from_master()


def set_party_addresses(quotation, decision):
	"""Point the Quotation at the addresses the tax rule compared, with their display text."""
	display_fields = {"customer_address": "address_display", "shipping_address_name": "shipping_address"}
	addresses = {
		"company_address": ("company_address_display", decision.company_address),
		decision.customer_address_field: (
			display_fields[decision.customer_address_field],
			decision.customer_address,
		),
	}
	for fieldname, (display_field, address) in addresses.items():
		if not address or not quotation.meta.has_field(fieldname) or quotation.get(fieldname) == address:
			continue
		if frappe.db.exists("Address", address):
			quotation.set(fieldname, address)
			quotation.set(display_field, get_address_display(address))


def save_quotation(quotation, request):
	"""Insert or save; a validation error is thrown once, naming the request and keeping its message."""
	try:
		quotation.save()
	except frappe.ValidationError as error:
		frappe.clear_messages()
		frappe.throw(
			_("{0}: the Quotation could not be created: {1}").format(request.name, str(error)), type(error)
		)
