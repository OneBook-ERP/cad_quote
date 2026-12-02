from unittest.mock import patch

import erpnext
import frappe

from cad_quote.builders import taxes
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.quotation_case import QuotationTestCase

IGNORE_TEST_RECORD_DEPENDENCIES = (*ERPNEXT_LINK_DEPENDENCIES, "Address")
IN_STATE = "Output GST In-state - FZN"
OUT_STATE = "Output GST Out-state - FZN"
COMPANY_ADDRESS = "CQTEST-company-address"


class TestQuotationTaxes(QuotationTestCase):
	"""Location rule: company state vs customer billing state picks the GST template."""

	def setUp(self):
		super().setUp()
		self.patch_tax_template(None, in_state=IN_STATE, out_of_state=OUT_STATE)

	def test_same_state_applies_in_state_cgst_and_sgst(self):
		self.patch_company_state("Tamil Nadu")
		address = self.make_customer_address("Tamil Nadu")
		quotation, request = self.quote(self.run_test_request())
		self.assertEqual(quotation.taxes_and_charges, IN_STATE)
		self.assertEqual(get_tax_heads(quotation), ["CGST", "SGST"])
		self.assertTotalsMatchRate(quotation, 18)
		self.assertEqual(quotation.customer_address, address)
		self.assertFalse(get_tax_flags(request))

	def test_other_state_applies_out_of_state_igst(self):
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Karnataka")
		quotation, request = self.quote(self.run_test_request())
		self.assertEqual(quotation.taxes_and_charges, OUT_STATE)
		self.assertEqual(get_tax_heads(quotation), ["IGST"])
		self.assertTotalsMatchRate(quotation, 18)
		self.assertFalse(get_tax_flags(request))

	def test_fixed_template_overrides_the_location_rule(self):
		self.patch_tax_template(OUT_STATE, in_state=IN_STATE, out_of_state=OUT_STATE)
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Tamil Nadu")
		quotation, _ = self.quote(self.run_test_request())
		self.assertEqual(quotation.taxes_and_charges, OUT_STATE)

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

	def test_customer_without_billing_address_is_undetermined(self):
		self.patch_company_state("Tamil Nadu")
		quotation, request = self.quote(self.run_test_request())
		self.assertFalse(quotation.taxes)
		messages = [row.message for row in get_tax_flags(request)]
		self.assertEqual(len(messages), 1)
		self.assertIn(f"Customer {self.customer} has no billing address with a state", messages[0])

	def test_state_compare_ignores_case_and_whitespace(self):
		self.patch_company_state("Tamil Nadu")
		address = self.make_customer_address("Tamil Nadu")
		frappe.db.set_value("Address", address, {"state": "  tamil   NADU ", "gst_state": "  tamil   NADU "})
		self.assertEqual(taxes.get_tax_template(self.company, self.customer)[0], IN_STATE)

	def test_gst_state_wins_over_state(self):
		self.patch_company_state("TN", gst_state="Tamil Nadu")
		address = self.make_customer_address("Tamil Nadu")
		frappe.db.set_value("Address", address, "state", "Madras")
		self.assertEqual(taxes.get_tax_template(self.company, self.customer)[0], IN_STATE)
		frappe.db.set_value("Address", address, "gst_state", "")
		template, reason = taxes.get_tax_template(self.company, self.customer)
		self.assertEqual(template, OUT_STATE, reason)

	def test_primary_address_wins_over_other_billing_addresses(self):
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Tamil Nadu")
		primary = self.make_customer_address("Karnataka")
		frappe.db.set_value("Customer", self.customer, "customer_primary_address", primary)
		self.assertEqual(taxes.get_tax_template(self.company, self.customer)[0], OUT_STATE)

	def test_missing_branch_template_names_the_setting(self):
		self.patch_tax_template(None, in_state=IN_STATE, out_of_state=None)
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Karnataka")
		template, reason = taxes.get_tax_template(self.company, self.customer)
		self.assertIsNone(template)
		self.assertIn("Out-of-state Tax Template", reason)

	def test_template_change_between_runs_replaces_tax_rows(self):
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Tamil Nadu")
		quotation, request = self.quote(self.run_test_request())
		self.assertEqual(get_tax_heads(quotation), ["CGST", "SGST"])
		self.patch_company_state("Kerala")
		again, request = self.quote(request)
		self.assertEqual(again.name, quotation.name)
		self.assertEqual(again.taxes_and_charges, OUT_STATE)
		self.assertEqual(get_tax_heads(again), ["IGST"])
		self.assertTotalsMatchRate(again, 18)

	def test_same_template_rerun_keeps_edited_taxes(self):
		self.patch_company_state("Tamil Nadu")
		self.make_customer_address("Tamil Nadu")
		quotation, request = self.quote(self.run_test_request())
		quotation.taxes[0].rate = 6
		quotation.save()
		again, _ = self.quote(request)
		self.assertEqual(sorted(row.rate for row in again.taxes), [6, 9])

	@property
	def company(self) -> str:
		return erpnext.get_default_company()

	def test_company_address_lookup_reads_own_enabled_addresses(self):
		address = frappe._dict(name=COMPANY_ADDRESS, state="Tamil Nadu")
		with (
			patch.object(taxes, "get_address_fields", return_value=["name", "state"]),
			patch.object(frappe, "get_all", return_value=[address]) as get_all,
		):
			self.assertEqual(taxes.get_company_address(self.company), address)
		filters = get_all.call_args.kwargs["filters"]
		self.assertIn(["Dynamic Link", "link_doctype", "=", "Company"], filters)
		self.assertIn(["Dynamic Link", "link_name", "=", self.company], filters)
		self.assertIn(["is_your_company_address", "=", 1], filters)
		self.assertIn(["disabled", "=", 0], filters)
		with (
			patch.object(taxes, "get_address_fields", return_value=["name", "state"]),
			patch.object(frappe, "get_all", return_value=[]),
		):
			self.assertIsNone(taxes.get_company_address(self.company))

	def patch_company_state(self, state: str, gst_state: str | None = None):
		self.patch_company_address(
			frappe._dict(name=COMPANY_ADDRESS, state=state, gst_state=gst_state or state)
		)

	def patch_company_address(self, address):
		patcher = patch.object(taxes, "get_company_address", return_value=address)
		patcher.start()
		self.addCleanup(patcher.stop)

	def make_customer_address(self, state: str) -> str:
		address = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": f"CQTEST-{self.token}",
				"address_type": "Billing",
				"address_line1": "CQTEST street",
				"city": "CQTEST city",
				"country": "India",
				"state": state,
				"links": [{"link_doctype": "Customer", "link_name": self.customer}],
			}
		).insert()
		self.addCleanup(frappe.delete_doc, "Address", address.name, force=True, ignore_missing=True)
		return address.name

	def assertTotalsMatchRate(self, quotation, rate: float):
		self.assertAlmostEqual(
			quotation.total_taxes_and_charges, quotation.net_total * rate / 100, delta=0.02
		)
		self.assertAlmostEqual(
			quotation.grand_total, quotation.net_total + quotation.total_taxes_and_charges, places=2
		)


def get_tax_heads(quotation) -> list[str]:
	"""GST head of each tax row, e.g. CGST, from accounts like 'Output Tax CGST - FZN'."""
	return sorted(row.account_head.split()[2] for row in quotation.taxes)


def get_tax_flags(request) -> list:
	codes = ("NO_TAX_TEMPLATE", "TAX_TEMPLATE_UNDETERMINED")
	return [row for row in request.review_flags if row.code in codes]
