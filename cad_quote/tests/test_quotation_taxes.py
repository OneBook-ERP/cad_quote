from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.tax_case import IN_STATE, OUT_STATE, TaxTestCase, get_tax_flags, get_tax_rows

IGNORE_TEST_RECORD_DEPENDENCIES = (*ERPNEXT_LINK_DEPENDENCIES, "Address")
IN_STATE_ROWS = [("CGST", 9.0), ("SGST", 9.0)]
OUT_STATE_ROWS = [("IGST", 18.0)]


class TestQuotationTaxes(TaxTestCase):
	"""The Quotation builder applies the location rule's template, addresses and flags."""

	def test_same_state_applies_in_state_cgst_and_sgst(self):
		self.patch_company_state("Tamil Nadu")
		address = self.make_customer_address("Tamil Nadu")
		quotation, request = self.quote(self.run_test_request())
		self.assertEqual(quotation.taxes_and_charges, IN_STATE)
		self.assertTaxRows(quotation, IN_STATE_ROWS)
		self.assertEqual(quotation.customer_address, address)
		self.assertTrue(quotation.address_display)
		self.assertFalse(get_tax_flags(request))

	def test_other_state_applies_out_of_state_igst(self):
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Karnataka")
		quotation, request = self.quote(self.run_test_request())
		self.assertEqual(quotation.taxes_and_charges, OUT_STATE)
		self.assertTaxRows(quotation, OUT_STATE_ROWS)
		self.assertFalse(get_tax_flags(request))

	def test_fixed_template_overrides_the_location_rule(self):
		self.patch_tax_template(OUT_STATE, in_state=IN_STATE, out_of_state=OUT_STATE)
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Tamil Nadu")
		quotation, _ = self.quote(self.run_test_request())
		self.assertEqual(quotation.taxes_and_charges, OUT_STATE)
		self.assertTaxRows(quotation, OUT_STATE_ROWS)

	def test_company_without_address_is_undetermined(self):
		self.patch_company_address(None)
		self.make_customer_address("Tamil Nadu")
		quotation, request = self.quote(self.run_test_request())
		self.assertFalse(quotation.taxes)
		self.assertFalse(quotation.taxes_and_charges)
		flags = get_tax_flags(request)
		self.assertEqual([(row.code, row.severity) for row in flags], [("TAX_TEMPLATE_UNDETERMINED", "warn")])
		self.assertIn("Company", flags[0].message)
		self.assertIn("has no address with a state", flags[0].message)
		self.assertIn("no taxes were added by CAD Quote", flags[0].message)

	def test_customer_without_billing_address_is_undetermined(self):
		self.patch_company_state("Tamil Nadu")
		quotation, request = self.quote(self.run_test_request())
		self.assertFalse(quotation.taxes)
		messages = [row.message for row in get_tax_flags(request)]
		self.assertEqual(len(messages), 1)
		self.assertIn(f"Customer {self.customer} has no billing address", messages[0])

	def test_shipping_basis_compares_and_sets_the_shipping_address(self):
		self.patch_basis("Shipping Address")
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Tamil Nadu")
		shipping = self.make_customer_address("Karnataka", address_type="Shipping", is_shipping_address=1)
		quotation, request = self.quote(self.run_test_request())
		self.assertEqual(quotation.taxes_and_charges, OUT_STATE)
		self.assertTaxRows(quotation, OUT_STATE_ROWS)
		self.assertEqual(quotation.shipping_address_name, shipping)
		self.assertFalse(get_tax_flags(request))

	def test_shipping_basis_without_shipping_address_is_undetermined(self):
		self.patch_basis("Shipping Address")
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Tamil Nadu")
		quotation, request = self.quote(self.run_test_request())
		self.assertFalse(quotation.taxes)
		messages = [row.message for row in get_tax_flags(request)]
		self.assertEqual(len(messages), 1)
		self.assertIn(f"Customer {self.customer} has no shipping address", messages[0])

	def test_template_change_between_runs_replaces_tax_rows(self):
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Tamil Nadu")
		quotation, request = self.quote(self.run_test_request())
		self.assertTaxRows(quotation, IN_STATE_ROWS)
		self.patch_company_state("Kerala")
		again, request = self.quote(request)
		self.assertEqual(again.name, quotation.name)
		self.assertEqual(again.taxes_and_charges, OUT_STATE)
		self.assertTaxRows(again, OUT_STATE_ROWS)

	def test_same_template_rerun_keeps_edited_taxes(self):
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Tamil Nadu")
		quotation, request = self.quote(self.run_test_request())
		quotation.taxes[0].rate = 6
		quotation.save()
		again, _ = self.quote(request)
		self.assertEqual(sorted(rate for _, rate in get_tax_rows(again)), [6, 9])
