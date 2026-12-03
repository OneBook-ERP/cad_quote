from unittest.mock import patch

import erpnext
import frappe
from frappe.utils import add_days, escape_html, getdate, today

from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.item_bom_case import get_snapshot_card
from cad_quote.tests.quotation_case import (
	QUOTATION,
	WORKBOOK_WELDS,
	QuotationTestCase,
	get_engine_prices,
	get_line_rates,
	make_manual_item,
)

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
USER_TERMS = "<p>CQTEST payment 50% advance</p>"


class TestQuotationRefresh(QuotationTestCase):
	def test_tier_table_field_lists_every_quantity_and_prints(self):
		quotation, request = self.quote(self.run_test_request())
		self.assertFalse(quotation.terms)
		self.assertIn("ordered together", quotation.cq_tier_table)
		for row in request.assemblies:
			self.assertIn(escape_html(row.item_code), quotation.cq_tier_table)
		first, *others = request.get_quantities()
		self.assertIn(f"<th>Qty {first} (quoted)</th>", quotation.cq_tier_table)
		for quantity in others:
			self.assertIn(f"<th>Qty {quantity}</th>", quotation.cq_tier_table)
		self.assertEqual(quotation.cq_tier_table.count("<tr>"), 1 + len(request.assemblies))
		html = frappe.get_print("Quotation", quotation.name, print_format="Standard", no_letterhead=1)
		self.assertIn(escape_html(request.assemblies[0].item_code), html)
		self.assertIn("Quantity Breaks", html)

	def test_rerun_refreshes_owned_lines_and_keeps_user_edits(self):
		quotation, request = self.quote(self.run_test_request())
		quotation.append("items", {"item_code": make_manual_item(), "qty": 1, "rate": 350, "uom": "Nos"})
		quotation.terms = USER_TERMS
		quotation.save()
		owned_names = {line.item_code: line.name for line in quotation.items if line.cq_request}
		old_table = quotation.cq_tier_table
		again, request = self.quote(request, WORKBOOK_WELDS)
		self.assertEqual((again.name, again.docstatus), (quotation.name, 0))
		self.assertEqual(len(again.items), 3)
		self.assertEqual({line.item_code: line.name for line in again.items if line.cq_request}, owned_names)
		manual = [line for line in again.items if not line.cq_request]
		self.assertEqual([(line.item_code, line.rate) for line in manual], [(make_manual_item(), 350)])
		self.assertEqual([line.idx for line in again.items], [1, 2, 3])
		expected = get_engine_prices(request, get_snapshot_card(request), WORKBOOK_WELDS)
		self.assertEqual(get_line_rates(again), expected)
		self.assertEqual(again.terms, USER_TERMS)
		self.assertEqual(again.cq_tier_table.count("<table>"), 1)
		self.assertNotEqual(again.cq_tier_table, old_table)

	def test_rerun_after_valid_till_passed_sets_a_new_one(self):
		quotation, request = self.quote(self.run_test_request())
		past = add_days(today(), -40)
		frappe.db.set_value(
			"Quotation", quotation.name, {"transaction_date": past, "valid_till": add_days(past, 10)}
		)
		with patch(f"{QUOTATION}.get_validity_days", return_value=30):
			again, _ = self.quote(request)
		self.assertEqual(getdate(again.transaction_date), getdate(today()))
		self.assertEqual(getdate(again.valid_till), getdate(add_days(today(), 30)))

	def test_rerun_on_a_later_day_regenerates_the_payment_schedule(self):
		quotation, request = self.quote(self.run_test_request())
		owned_names = {line.item_code: line.name for line in quotation.items}
		past = add_days(today(), -1)
		frappe.db.set_value("Quotation", quotation.name, "transaction_date", past)
		frappe.db.set_value("Payment Schedule", {"parent": quotation.name}, "due_date", past)
		again, _ = self.quote(request)
		self.assertEqual((again.name, again.docstatus), (quotation.name, 0))
		self.assertEqual({line.item_code: line.name for line in again.items}, owned_names)
		schedule = [(getdate(row.due_date), row.payment_amount) for row in again.payment_schedule]
		self.assertEqual(schedule, [(getdate(today()), again.rounded_total or again.grand_total)])

	def test_rerun_on_the_same_day_keeps_an_edited_payment_schedule(self):
		quotation, request = self.quote(self.run_test_request())
		half = quotation.grand_total / 2
		quotation.set("payment_schedule", [])
		for days in (0, 30):
			quotation.append(
				"payment_schedule",
				{"due_date": add_days(today(), days), "invoice_portion": 50, "payment_amount": half},
			)
		quotation.save()
		again, _ = self.quote(request)
		self.assertEqual(
			[getdate(row.due_date) for row in again.payment_schedule],
			[getdate(today()), getdate(add_days(today(), 30))],
		)

	def test_opportunity_is_copied(self):
		opportunity = self.make_opportunity()
		request = self.run_test_request()
		request.opportunity = opportunity
		quotation, _ = self.quote(request)
		self.assertEqual(quotation.opportunity, opportunity)

	def test_no_template_rerun_leaves_existing_taxes(self):
		quotation, request = self.quote(self.run_test_request())
		taxes = [(row.account_head, row.rate) for row in quotation.taxes]
		self.assertTrue(taxes)
		self.patch_tax_template(None)
		again, request = self.quote(request)
		self.assertEqual([(row.account_head, row.rate) for row in again.taxes], taxes)
		messages = [row.message for row in request.review_flags if row.code == "NO_TAX_TEMPLATE"]
		self.assertEqual(len(messages), 1)
		self.assertIn("existing taxes left unchanged", messages[0])

	def make_opportunity(self) -> str:
		opportunity = frappe.get_doc(
			{
				"doctype": "Opportunity",
				"opportunity_from": "Customer",
				"party_name": self.customer,
				"company": erpnext.get_default_company(),
				"title": "CQTEST opportunity",
			}
		).insert()
		self.addCleanup(frappe.delete_doc, "Opportunity", opportunity.name, force=True, ignore_missing=True)
		return opportunity.name
