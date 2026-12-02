from unittest.mock import patch

import frappe

from cad_quote.builders import addresses, taxes
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.tax_case import COMPANY_ADDRESS, IN_STATE, OUT_STATE, TaxTestCase

IGNORE_TEST_RECORD_DEPENDENCIES = (*ERPNEXT_LINK_DEPENDENCIES, "Address")
TEMPLATE = "Sales Taxes and Charges Template"


class TestTaxRule(TaxTestCase):
	"""get_tax_decision: which addresses are compared, how states compare, and when it refuses."""

	def get_template(self):
		return get_template_and_reason(self.company, self.customer)

	def test_state_compare_ignores_case_and_whitespace(self):
		self.patch_company_state("Tamil Nadu")
		address = self.make_customer_address("Tamil Nadu")
		frappe.db.set_value("Address", address, {"state": "  tamil   NADU ", "gst_state": "  tamil   NADU "})
		self.assertEqual(self.get_template()[0], IN_STATE)

	def test_gst_states_on_both_sides_decide(self):
		self.patch_company_state("TN", gst_state="Tamil Nadu")
		address = self.make_customer_address("Tamil Nadu")
		frappe.db.set_value("Address", address, "state", "Madras")
		self.assertEqual(self.get_template()[0], IN_STATE)
		frappe.db.set_value("Address", address, "gst_state", "Kerala")
		self.assertEqual(self.get_template()[0], OUT_STATE)

	def test_customer_without_gst_state_is_undetermined(self):
		self.patch_company_state("Tamil Nadu")
		address = self.make_customer_address("Tamil Nadu")
		frappe.db.set_value("Address", address, {"state": "Madras", "gst_state": ""})
		self.assertEqual(self.get_template(), (None, f"Address {address} has no GST State (re-save it)"))

	def test_company_without_gst_state_is_undetermined(self):
		self.patch_company_state("Tamil Nadu", gst_state="")
		self.make_customer_address("Tamil Nadu")
		self.assertEqual(self.get_template(), (None, f"Address {COMPANY_ADDRESS} has no GST State (re-save it)"))

	def test_customer_outside_india_is_undetermined(self):
		self.patch_company_state("Tamil Nadu")
		address = self.make_customer_address("California", country="United States")
		template, reason = self.get_template()
		self.assertIsNone(template)
		self.assertEqual(reason, f"Address {address} is outside India (United States); choose the template manually")

	def test_sez_customer_is_undetermined(self):
		"""IC zero-rates SEZ supply unless is_export_with_gst, so CAD Quote does not pick IGST for it."""
		self.patch_company_state("Tamil Nadu")
		address = self.make_customer_address("Karnataka")
		frappe.db.set_value("Address", address, "gst_category", "SEZ")
		self.assertEqual(
			self.get_template(), (None, f"Address {address} has GST category SEZ; choose the template manually")
		)

	def test_without_india_compliance_state_is_compared(self):
		self.patch_company_state(" madras ", gst_state="")
		address = self.make_customer_address("Tamil Nadu")
		frappe.db.set_value("Address", address, {"state": "Madras", "gst_state": ""})
		with patch.object(addresses, "has_gst_state", return_value=False):
			self.assertEqual(self.get_template()[0], IN_STATE)
			frappe.db.set_value("Address", address, "state", "")
			self.assertEqual(self.get_template(), (None, f"Address {address} has no state"))

	def test_primary_address_wins_over_other_billing_addresses(self):
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Tamil Nadu")
		self.set_primary_address(self.make_customer_address("Karnataka", address_type="Shipping"))
		template, reason = self.get_template()
		self.assertEqual(template, OUT_STATE, reason)

	def test_billing_basis_ignores_shipping_address(self):
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Tamil Nadu")
		shipping = self.make_customer_address("Karnataka", address_type="Shipping", is_shipping_address=1)
		self.assertEqual(get_template_and_reason(self.company, self.customer, shipping)[0], IN_STATE)
		self.patch_basis("Shipping Address")
		self.assertEqual(get_template_and_reason(self.company, self.customer, shipping)[0], OUT_STATE)

	def test_missing_branch_template_names_the_setting(self):
		self.patch_tax_template(None, in_state=IN_STATE, out_of_state=None)
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Karnataka")
		template, reason = self.get_template()
		self.assertIsNone(template)
		self.assertIn("Out-of-state Tax Template", reason)

	def test_disabled_template_is_refused_at_use_time(self):
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Tamil Nadu")
		frappe.db.set_value(TEMPLATE, IN_STATE, "disabled", 1)
		self.addCleanup(frappe.db.set_value, TEMPLATE, IN_STATE, "disabled", 0)
		template, reason = self.get_template()
		self.assertIsNone(template)
		self.assertIn(f"{IN_STATE} is disabled or not a template of {self.company}", reason)
		self.assertEqual(get_template_and_reason("CQTEST other company", self.customer)[0], None)

	def test_company_address_lookup_reads_own_enabled_addresses(self):
		address = frappe._dict(name=COMPANY_ADDRESS, state="Tamil Nadu")
		with (
			patch.object(addresses, "get_address_fields", return_value=["name", "state"]),
			patch.object(frappe, "get_all", return_value=[address]) as get_all,
		):
			self.assertEqual(addresses.get_company_address(self.company), address)
		filters = get_all.call_args.kwargs["filters"]
		self.assertIn(["Dynamic Link", "link_doctype", "=", "Company"], filters)
		self.assertIn(["Dynamic Link", "link_name", "=", self.company], filters)
		self.assertIn(["is_your_company_address", "=", 1], filters)
		self.assertIn(["disabled", "=", 0], filters)
		with (
			patch.object(addresses, "get_address_fields", return_value=["name", "state"]),
			patch.object(frappe, "get_all", return_value=[]),
		):
			self.assertIsNone(addresses.get_company_address(self.company))

	def test_company_address_query_prefers_primary_and_skips_disabled(self):
		other = self.make_company_address("Karnataka")
		primary = self.make_company_address("Kerala", is_primary_address=1)
		self.assertEqual(addresses.get_company_address(self.company).name, primary)
		frappe.db.set_value("Address", primary, "disabled", 1)
		found = addresses.get_company_address(self.company)
		self.assertEqual((found.name, found.gst_state), (other, "Karnataka"))


def get_template_and_reason(company: str, customer: str, shipping_address: str | None = None) -> tuple:
	decision = taxes.get_tax_decision(company, customer, shipping_address)
	return decision.template, decision.reason
