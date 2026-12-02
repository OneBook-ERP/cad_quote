from dataclasses import dataclass

import frappe

SETTINGS = "CAD Quote Settings"
TAX_SETTINGS = ("sales_taxes_template", "in_state_tax_template", "out_of_state_tax_template")
NO_TAX_TEMPLATE = "NO_TAX_TEMPLATE"
TAX_TEMPLATE_UNDETERMINED = "TAX_TEMPLATE_UNDETERMINED"
BRANCH_LABELS = {
	"in_state_tax_template": "In-state Tax Template",
	"out_of_state_tax_template": "Out-of-state Tax Template",
}


@dataclass(frozen=True)
class TaxDecision:
	"""The chosen template (or None with the flag code to raise), why, and the addresses compared."""

	template: str | None
	reason: str
	flag_code: str | None = None
	company_address: str | None = None
	customer_address: str | None = None


def get_tax_template(company: str, customer: str) -> tuple[str | None, str]:
	"""Template for a Quotation from company to customer, or None, with a short reason."""
	decision = get_tax_decision(company, customer)
	return decision.template, decision.reason


def get_tax_decision(company: str, customer: str) -> TaxDecision:
	"""Fixed template if set; else in-state or out-of-state by comparing company and customer states."""
	settings = get_tax_settings()
	if settings.sales_taxes_template:
		return TaxDecision(settings.sales_taxes_template, "fixed tax template in CAD Quote Settings")
	if not settings.in_state_tax_template and not settings.out_of_state_tax_template:
		return TaxDecision(None, "no tax templates in CAD Quote Settings", NO_TAX_TEMPLATE)
	company_address = get_company_address(company)
	if not get_address_state(company_address):
		reason = f"Company {company} has no address with a state (mark one as Your Company Address)"
		return TaxDecision(None, reason, TAX_TEMPLATE_UNDETERMINED)
	customer_address = get_customer_address(customer)
	if not get_address_state(customer_address):
		reason = f"Customer {customer} has no billing address with a state"
		return TaxDecision(None, reason, TAX_TEMPLATE_UNDETERMINED)
	return get_location_decision(settings, company_address, customer_address)


def get_location_decision(settings, company_address, customer_address) -> TaxDecision:
	is_same_state = get_address_state(company_address) == get_address_state(customer_address)
	fieldname = "in_state_tax_template" if is_same_state else "out_of_state_tax_template"
	where = "same state" if is_same_state else "different states"
	addresses = {"company_address": company_address.name, "customer_address": customer_address.name}
	if not settings.get(fieldname):
		reason = f"company and customer are in {where} but {BRANCH_LABELS[fieldname]} is not set in CAD Quote Settings"
		return TaxDecision(None, reason, TAX_TEMPLATE_UNDETERMINED, **addresses)
	return TaxDecision(settings.get(fieldname), f"company and customer are in {where}", **addresses)


def get_tax_settings() -> frappe._dict:
	return frappe._dict(
		{fieldname: frappe.db.get_single_value(SETTINGS, fieldname) for fieldname in TAX_SETTINGS}
	)


def get_address_state(address) -> str:
	"""Comparable state of an address: gst_state when set, else state; whitespace and case folded."""
	if not address:
		return ""
	value = address.get("gst_state") or address.get("state") or ""
	return " ".join(value.split()).casefold()


def get_company_address(company: str) -> frappe._dict | None:
	"""The company's enabled own address, primary first."""
	return get_linked_address("Company", company, {"is_your_company_address": 1})


def get_customer_address(customer: str) -> frappe._dict | None:
	"""The customer's primary address, else its first enabled billing address."""
	primary = frappe.db.get_value("Customer", customer, "customer_primary_address")
	if primary:
		address = frappe.db.get_value(
			"Address", {"name": primary, "disabled": 0}, get_address_fields(), as_dict=True
		)
		if address:
			return address
	return get_linked_address("Customer", customer, {"address_type": "Billing"})


def get_linked_address(link_doctype: str, link_name: str, filters: dict) -> frappe._dict | None:
	addresses = frappe.get_all(
		"Address",
		filters=[
			["Dynamic Link", "link_doctype", "=", link_doctype],
			["Dynamic Link", "link_name", "=", link_name],
			["disabled", "=", 0],
			*[[fieldname, "=", value] for fieldname, value in filters.items()],
		],
		fields=get_address_fields(),
		order_by="is_primary_address desc, creation asc",
		limit=1,
	)
	return addresses[0] if addresses else None


def get_address_fields() -> list[str]:
	"""Address fields to read; gst_state only exists with India Compliance."""
	has_gst_state = frappe.get_meta("Address").has_field("gst_state")
	return ["name", "state", "gst_state"] if has_gst_state else ["name", "state"]
