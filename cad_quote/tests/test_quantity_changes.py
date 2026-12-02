import json

import frappe

from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.quotation_case import QuotationTestCase

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES


class TestQuantityChanges(QuotationTestCase):
	def test_changed_quantities_reprice_on_save(self):
		request = self.run_test_request()
		request.quantities = "1,5,10"
		request.save()
		tier_ten = {row.drawing_number: get_tier(row, 10) for row in request.assemblies}
		request.quantities = "10"
		request.save()
		request.reload()
		for row in request.assemblies:
			self.assertEqual(list(json.loads(row.tier_prices)), ["10"])
			self.assertEqual(row.quoted_unit_price, tier_ten[row.drawing_number])
		quotation, request = self.quote(request)
		rates = {line.item_code: (line.qty, line.rate) for line in quotation.items}
		for row in request.assemblies:
			self.assertEqual(rates[row.item_code], (10, tier_ten[row.drawing_number]))
		self.assertIn("<th>Qty 10 (quoted)</th>", quotation.cq_tier_table)
		self.assertNotIn("<th>Qty 1</th>", quotation.cq_tier_table)

	def test_prices_of_other_quantities_are_refused(self):
		request = self.run_test_request()
		frappe.db.set_value("CAD Quote Request", request.name, "quantities", "10")
		request.reload()
		with self.assertRaisesRegex(frappe.ValidationError, "Reprice"):
			request.create_quotation()

	def test_quoted_price_off_the_first_tier_is_refused(self):
		request = self.run_test_request()
		row = request.assemblies[0]
		frappe.db.set_value("CAD Quote Assembly", row.name, "quoted_unit_price", row.quoted_unit_price + 5)
		request.reload()
		with self.assertRaisesRegex(frappe.ValidationError, "Reprice"):
			request.create_quotation()


def get_tier(row, quantity: int) -> float:
	return json.loads(row.tier_prices)[str(quantity)]["quoted_unit_price"]
