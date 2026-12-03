from unittest.mock import patch

import erpnext
import frappe

from cad_quote.builders import taxes
from cad_quote.tests.quotation_case import QuotationTestCase

IN_STATE = "Output GST In-state - FZN"
OUT_STATE = "Output GST Out-state - FZN"
COMPANY_ADDRESS = "CQTEST-company-address"
TAX_FLAGS = ("NO_TAX_TEMPLATE", "TAX_TEMPLATE_UNDETERMINED")


class TaxTestCase(QuotationTestCase):
	"""QuotationTestCase with both branch templates set, a patched company address and CQTEST addresses."""

	def setUp(self):
		super().setUp()
		self.patch_tax_template(None, in_state=IN_STATE, out_of_state=OUT_STATE)
		self.patch_basis("Billing Address")

	@property
	def company(self) -> str:
		return erpnext.get_default_company()

	def patch_basis(self, basis: str):
		"""Accounts Settings "Determine Address Tax Category From", read without touching the real value."""
		self.start_patch(patch.object(taxes, "get_address_basis", return_value=basis))

	def patch_company_state(self, state: str, gst_state: str | None = None):
		address = frappe._dict(
			name=COMPANY_ADDRESS,
			state=state,
			gst_state=state if gst_state is None else gst_state,
			country="India",
			gst_category="Unregistered",
		)
		self.patch_company_address(address)

	def patch_company_address(self, address):
		self.start_patch(patch.object(taxes, "get_company_address", return_value=address))

	def start_patch(self, patcher):
		patcher.start()
		self.addCleanup(patcher.stop)

	def make_customer_address(self, state: str, **values) -> str:
		"""A CQTEST billing address of the test customer; values override type, country and flags."""
		return self.make_address(state, "Customer", self.customer, values)

	def make_company_address(self, state: str, **values) -> str:
		values = {"is_your_company_address": 1, **values}
		return self.make_address(state, "Company", self.company, values)

	def make_address(self, state: str, link_doctype: str, link_name: str, values: dict) -> str:
		address = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": f"CQTEST-{self.token}",
				"address_type": "Billing",
				"address_line1": "CQTEST street",
				"city": "CQTEST city",
				"country": "India",
				"state": state,
				"links": [{"link_doctype": link_doctype, "link_name": link_name}],
				**values,
			}
		).insert()
		self.addCleanup(frappe.delete_doc, "Address", address.name, force=True, ignore_missing=True)
		return address.name

	def set_primary_address(self, address: str):
		frappe.db.set_value("Customer", self.customer, "customer_primary_address", address)
		self.addCleanup(frappe.db.set_value, "Customer", self.customer, "customer_primary_address", None)

	def assertTaxRows(self, quotation, rows: list[tuple[str, float]]):
		"""Tax rows as (GST head, rate), and totals consistent with those rates."""
		self.assertEqual(get_tax_rows(quotation), rows)
		rate = sum(rate for _, rate in rows)
		expected = quotation.net_total * rate / 100
		self.assertAlmostEqual(quotation.total_taxes_and_charges, expected, delta=0.02)
		self.assertAlmostEqual(
			quotation.grand_total, quotation.net_total + quotation.total_taxes_and_charges, places=2
		)


def get_tax_rows(quotation) -> list[tuple[str, float]]:
	"""(GST head, rate) per tax row, e.g. ("CGST", 9.0) from 'Output Tax CGST - FZN'."""
	return sorted((row.account_head.split()[2], row.rate) for row in quotation.taxes)


def get_tax_flags(request) -> list:
	return [row for row in request.review_flags if row.code in TAX_FLAGS]
