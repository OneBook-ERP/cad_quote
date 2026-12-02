import frappe

SHIPPING_BASIS = "Shipping Address"
# IC zero-rates these (LUT) or charges IGST by the is_export_with_gst choice, so CAD Quote never guesses.
EXPORT_GST_CATEGORIES = ("Overseas", "SEZ")


def get_address_basis() -> str:
	"""Billing Address or Shipping Address, as ERPNext and India Compliance pick the place of supply."""
	basis = frappe.db.get_single_value("Accounts Settings", "determine_address_tax_category_from")
	return basis or "Billing Address"


def get_company_address(company: str) -> frappe._dict | None:
	"""The company's enabled own address, primary first."""
	return get_linked_address("Company", company, {"is_your_company_address": 1})


def get_customer_address(
	customer: str, is_shipping: bool = False, shipping_address: str | None = None
) -> frappe._dict | None:
	"""The customer address the tax rule compares, by the Accounts Settings basis.

	Billing basis: the customer's primary address (which may be a Shipping-type address), else its first
	enabled billing address. Shipping basis: the given shipping address, else its preferred shipping one.
	"""
	if is_shipping:
		return get_enabled_address(shipping_address) or get_linked_address(
			"Customer", customer, {"is_shipping_address": 1}
		)
	primary = frappe.db.get_value("Customer", customer, "customer_primary_address")
	return get_enabled_address(primary) or get_linked_address("Customer", customer, {"address_type": "Billing"})


def get_enabled_address(name: str | None) -> frappe._dict | None:
	if not name:
		return None
	return frappe.db.get_value("Address", {"name": name, "disabled": 0}, get_address_fields(), as_dict=True)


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


def has_gst_state() -> bool:
	"""India Compliance adds gst_state (and gst_category) to Address."""
	return frappe.get_meta("Address").has_field("gst_state")


def get_address_fields() -> list[str]:
	fields = ["name", "state", "country"]
	return [*fields, "gst_state", "gst_category"] if has_gst_state() else fields


def get_address_problem(address, customer: str | None = None) -> str | None:
	"""Why this address cannot be compared, or None. With IC both sides must carry a GST State."""
	if has_gst_state():
		if address.country and address.country != "India":
			return f"Address {address.name} is outside India ({address.country}); choose the template manually"
		category = address.gst_category or (customer and frappe.db.get_value("Customer", customer, "gst_category"))
		if category in EXPORT_GST_CATEGORIES:
			return f"Address {address.name} has GST category {category}; choose the template manually"
		if not address.gst_state:
			return f"Address {address.name} has no GST State (re-save it)"
	elif not address.state:
		return f"Address {address.name} has no state"
	return None


def get_address_state(address) -> str:
	"""Comparable state: gst_state with India Compliance, else state; whitespace and case folded."""
	value = address.gst_state if has_gst_state() else address.state
	return " ".join((value or "").split()).casefold()
