from dataclasses import dataclass

import frappe

from cad_quote.builders.addresses import (
	SHIPPING_BASIS,
	get_address_basis,
	get_address_problem,
	get_address_state,
	get_company_address,
	get_customer_address,
)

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
	"""The chosen template (or None with the flag code to raise), why, and the addresses compared.

	customer_address_field is the Quotation field the compared customer address belongs in:
	customer_address on the billing basis, shipping_address_name on the shipping basis.
	"""

	template: str | None
	reason: str
	flag_code: str | None = None
	company_address: str | None = None
	customer_address: str | None = None
	customer_address_field: str = "customer_address"


def get_tax_template(
	company: str, customer: str, shipping_address: str | None = None
) -> tuple[str | None, str]:
	"""Template for a Quotation from company to customer, or None, with a short reason."""
	decision = get_tax_decision(company, customer, shipping_address)
	return decision.template, decision.reason


def get_tax_decision(company: str, customer: str, shipping_address: str | None = None) -> TaxDecision:
	"""Fixed template if set; else in-state or out-of-state by comparing company and customer states.

	The customer side follows Accounts Settings "Determine Address Tax Category From", as India
	Compliance does for the place of supply. A chosen template is re-checked against the company.
	"""
	settings = get_tax_settings()
	if settings.sales_taxes_template:
		fixed = TaxDecision(settings.sales_taxes_template, "fixed tax template in CAD Quote Settings")
		return check_template(fixed, company)
	if not settings.in_state_tax_template and not settings.out_of_state_tax_template:
		return TaxDecision(None, "no tax templates in CAD Quote Settings", NO_TAX_TEMPLATE)
	company_address = get_company_address(company)
	if not company_address:
		return undetermined(f"Company {company} has no address with a state (mark one as Your Company Address)")
	is_shipping = get_address_basis() == SHIPPING_BASIS
	customer_address = get_customer_address(customer, is_shipping, shipping_address)
	if not customer_address:
		return undetermined(f"Customer {customer} has no {'shipping' if is_shipping else 'billing'} address")
	problem = get_address_problem(company_address) or get_address_problem(customer_address, customer)
	if problem:
		return undetermined(problem)
	decision = get_location_decision(settings, company_address, customer_address, is_shipping)
	return check_template(decision, company)


def get_location_decision(settings, company_address, customer_address, is_shipping: bool) -> TaxDecision:
	is_same_state = get_address_state(company_address) == get_address_state(customer_address)
	fieldname = "in_state_tax_template" if is_same_state else "out_of_state_tax_template"
	where = "the same state" if is_same_state else "different states"
	reason = f"company address {company_address.name} and customer address {customer_address.name} are in {where}"
	addresses = {
		"company_address": company_address.name,
		"customer_address": customer_address.name,
		"customer_address_field": "shipping_address_name" if is_shipping else "customer_address",
	}
	if not settings.get(fieldname):
		reason = f"{reason} but {BRANCH_LABELS[fieldname]} is not set in CAD Quote Settings"
		return TaxDecision(None, reason, TAX_TEMPLATE_UNDETERMINED, **addresses)
	return TaxDecision(settings.get(fieldname), reason, **addresses)


def check_template(decision: TaxDecision, company: str) -> TaxDecision:
	"""Keep the decision only if its template is still enabled and belongs to the company."""
	if not decision.template:
		return decision
	filters = {"name": decision.template, "company": company, "disabled": 0}
	if frappe.db.exists("Sales Taxes and Charges Template", filters):
		return decision
	return undetermined(f"tax template {decision.template} is disabled or not a template of {company}")


def undetermined(reason: str) -> TaxDecision:
	return TaxDecision(None, reason, TAX_TEMPLATE_UNDETERMINED)


def get_tax_settings() -> frappe._dict:
	return frappe._dict(
		{fieldname: frappe.db.get_single_value(SETTINGS, fieldname) for fieldname in TAX_SETTINGS}
	)
