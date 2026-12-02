import erpnext
import frappe
from frappe import _
from frappe.utils import today

from cad_quote.builders.build import build_items_and_boms, validate_buildable
from cad_quote.builders.revisions import get_previous_revision_flag
from cad_quote.builders.terms import get_flag_text, get_tier_table, replace_tier_table
from cad_quote.engine.models import Flag
from cad_quote.quote_request.rows import QUOTATION_FLAGS, get_flag_row

DOCTYPE = "CAD Quote Request"
PRICE_LIST = "Standard Selling"
UOM = "Nos"


def create_quotation(request) -> str:
	"""Gate, build Items and BOMs, then create or refresh the draft Quotation, all in one transaction.

	Errors propagate so Frappe rolls the whole request back; nothing here commits.
	"""
	for permission in ("create", "write"):
		if not frappe.has_permission("Quotation", permission):
			frappe.throw(_("Not permitted to {0} Quotations").format(_(permission)), frappe.PermissionError)
	request.check_permission("write")
	validate_buildable(request)
	find_draft_quotation(request)
	build_items_and_boms(request)
	return upsert_quotation(request)


def upsert_quotation(request) -> str:
	"""The request's one draft Quotation, created or refreshed from the built rows; never submitted.

	Writes the quotation back-link and the NO_TAX_TEMPLATE / PREVIOUS_REVISION_QUOTED flags on the request.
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
	quotation.terms = replace_tier_table(quotation.terms, get_tier_table(request.assemblies))
	save_quotation(quotation, request)
	request.quotation = quotation.name
	request.save()
	return quotation.name


def validate_quotable(request):
	unbuilt = [
		row.drawing_number for row in request.assemblies if not row.item_code or not row.quoted_unit_price
	]
	if unbuilt or not request.assemblies:
		frappe.throw(
			_("Build Items and price every assembly before quoting: {0}").format(", ".join(unbuilt)),
			frappe.ValidationError,
		)


def find_draft_quotation(request) -> str | None:
	"""The linked Quotation, else a draft with a line of this request; a submitted or cancelled link is refused."""
	if request.quotation and frappe.db.exists("Quotation", request.quotation):
		docstatus = frappe.db.get_value("Quotation", request.quotation, "docstatus", for_update=True)
		if docstatus != 0:
			state = _("submitted") if docstatus == 1 else _("cancelled")
			frappe.throw(
				_("Quotation {0} is already {1}; cancel/amend it manually or create a new request.").format(
					request.quotation, state
				),
				frappe.ValidationError,
			)
		return request.quotation
	parents = frappe.get_all(
		"Quotation Item", {"cq_request": request.name, "parenttype": "Quotation"}, pluck="parent"
	)
	drafts = frappe.get_all(
		"Quotation", {"name": ["in", parents or [""]], "docstatus": 0}, pluck="name", order_by="creation desc"
	)
	return drafts[0] if drafts else None


def add_previous_revision_flags(request, quotation_name: str | None):
	for row in request.assemblies:
		flag = get_previous_revision_flag(row, quotation_name)
		if flag:
			request.append("review_flags", get_flag_row(flag, row.drawing_number))


def set_quotation_header(quotation, request):
	company = erpnext.get_default_company()
	if not company:
		frappe.throw(_("Set a default Company before creating Quotations"))
	price_list = frappe.db.get_value("Price List", {"name": PRICE_LIST, "selling": 1, "enabled": 1})
	if not price_list:
		frappe.throw(_("Enable the selling Price List {0}").format(PRICE_LIST))
	quotation.update(
		{
			"quotation_to": "Customer",
			"party_name": request.customer,
			"company": company,
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
			"selling_price_list": price_list,
			"transaction_date": today(),
			"order_type": "Sales",
			"ignore_pricing_rule": 1,
		}
	)


def set_quotation_items(quotation, request):
	"""One line per assembly at the first quantity; rate equals price_list_rate so no margin is derived."""
	quantity = request.get_quantities()[0]
	lines = []
	for row in request.assemblies:
		flags = [flag for flag in request.review_flags if flag.assembly == row.drawing_number]
		lines.append(
			{
				"item_code": row.item_code,
				"qty": quantity,
				"uom": UOM,
				"conversion_factor": 1,
				"rate": row.quoted_unit_price,
				"price_list_rate": row.quoted_unit_price,
				"cq_review_flags": get_flag_text(flags),
				"cq_request": request.name,
			}
		)
	quotation.set("items", lines)


def set_quotation_taxes(quotation, request):
	"""Taxes from the settings template; without one, no taxes and a warn flag."""
	template = get_sales_taxes_template()
	if not template:
		message = "no Sales Taxes and Charges Template in CAD Quote Settings; the Quotation has no taxes"
		request.append("review_flags", get_flag_row(Flag("NO_TAX_TEMPLATE", "warn", message), None))
		return
	quotation.taxes_and_charges = template
	quotation.set("taxes", [])
	quotation.append_taxes_from_master()


def save_quotation(quotation, request):
	"""Insert or save; a validation error keeps its message and names the request."""
	try:
		quotation.save()
	except frappe.ValidationError as error:
		frappe.throw(
			_("{0}: the Quotation could not be created: {1}").format(request.name, error), type(error)
		)


def get_sales_taxes_template() -> str | None:
	return frappe.db.get_single_value("CAD Quote Settings", "sales_taxes_template") or None
