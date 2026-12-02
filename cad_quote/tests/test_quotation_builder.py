import frappe

from cad_quote.builders.revisions import find_previous_revision
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.item_bom_case import OK_CHUTE, get_snapshot_card
from cad_quote.tests.quotation_case import (
	REJECTION_CHUTE,
	START_MARKER,
	WORKBOOK_WELDS,
	QuotationTestCase,
	get_engine_prices,
	get_line_rates,
	get_tax_template,
	make_submitted_quotation,
)
from cad_quote.tests.request_case import CA147_FILES

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
SHARED_SETUP_TOTAL = 3635
WORKBOOK_PRICES = {OK_CHUTE: 2460, REJECTION_CHUTE: 1730}


class TestQuotationBuilder(QuotationTestCase):
	def assertWithinFivePercent(self, actual: float, expected: float):
		self.assertLessEqual(abs(actual - expected), 0.05 * expected, f"{actual} vs {expected}")

	def test_workbook_welds_give_one_draft_at_engine_prices(self):
		quotation, request = self.quote(self.run_test_request(), WORKBOOK_WELDS)
		self.assertEqual(request.quotation, quotation.name)
		self.assertEqual((quotation.docstatus, quotation.quotation_to), (0, "Customer"))
		self.assertEqual((quotation.party_name, quotation.ignore_pricing_rule), (request.customer, 1))
		rates = get_line_rates(quotation)
		expected = get_engine_prices(request, get_snapshot_card(request), WORKBOOK_WELDS)
		self.assertEqual(rates, expected)
		self.assertWithinFivePercent(sum(rates.values()), SHARED_SETUP_TOTAL)
		first_quantity = request.get_quantities()[0]
		for line in quotation.items:
			self.assertEqual((line.qty, line.price_list_rate, line.uom), (first_quantity, line.rate, "Nos"))
			self.assertEqual(line.cq_request, request.name)
			self.assertTrue(line.cq_review_flags)
		self.assertEqual(len(quotation.items), 2)

	def test_each_assembly_alone_matches_the_workbook(self):
		for drawing_number, number in ((OK_CHUTE, "041"), (REJECTION_CHUTE, "031")):
			files = [name for name in CA147_FILES if f"-{number}-" in name]
			quotation, request = self.quote(self.run_test_request(files), WORKBOOK_WELDS)
			rates = get_line_rates(quotation)
			self.assertEqual(list(rates), [drawing_number])
			self.assertEqual(rates, get_engine_prices(request, get_snapshot_card(request), WORKBOOK_WELDS))
			self.assertWithinFivePercent(rates[drawing_number], WORKBOOK_PRICES[drawing_number])

	def test_estimated_weld_quotes_estimate_prices_and_says_so(self):
		quotation, request = self.quote(self.run_test_request())
		self.assertEqual(get_line_rates(quotation), get_engine_prices(request, get_snapshot_card(request)))
		for line in quotation.items:
			self.assertIn("WELD_ESTIMATED: ", line.cq_review_flags)
			lines = line.cq_review_flags.splitlines()
			self.assertEqual(len(lines), len(set(lines)))

	def test_taxes_come_from_the_settings_template(self):
		quotation, request = self.quote(self.run_test_request())
		self.assertEqual(quotation.taxes_and_charges, get_tax_template())
		self.assertTrue(quotation.taxes)
		self.assertNotIn("NO_TAX_TEMPLATE", [row.code for row in request.review_flags])

	def test_no_tax_template_warns_and_adds_no_taxes(self):
		self.patch_tax_template(None)
		quotation, request = self.quote(self.run_test_request())
		self.assertFalse(quotation.taxes)
		flags = [row.severity for row in request.review_flags if row.code == "NO_TAX_TEMPLATE"]
		self.assertEqual(flags, ["warn"])

	def test_tier_table_lists_every_quantity(self):
		quotation, request = self.quote(self.run_test_request())
		self.assertEqual(quotation.terms.count(START_MARKER), 1)
		for row in request.assemblies:
			self.assertIn(frappe.utils.escape_html(row.item_code), quotation.terms)
		for quantity in request.get_quantities():
			self.assertIn(f"<td>{quantity}</td>", quotation.terms)

	def test_previous_revision_is_flagged_with_the_delta(self):
		previous = make_submitted_quotation(self.customer, "A", 2000)
		quotation, request = self.quote(self.run_test_request())
		found = find_previous_revision(OK_CHUTE, "B")
		self.assertEqual((found["revision"], found["rate"], found["quotation"]), ("A", 2000, previous))
		self.assertEqual(find_previous_revision(OK_CHUTE, "A")["quotation"], quotation.name)
		self.assertIsNone(find_previous_revision(OK_CHUTE, "A", exclude_quotation=quotation.name))
		price = next(row.quoted_unit_price for row in request.assemblies if row.drawing_number == OK_CHUTE)
		flags = [row for row in request.review_flags if row.code == "PREVIOUS_REVISION_QUOTED"]
		self.assertEqual([(row.severity, row.assembly) for row in flags], [("info", OK_CHUTE)])
		for text in ("Rev A", "2,000.00", previous, f"{(price - 2000) / 2000 * 100:+.1f}%"):
			self.assertIn(text, flags[0].message)
		line = next(line for line in quotation.items if line.item_code.startswith(OK_CHUTE))
		self.assertIn("PREVIOUS_REVISION_QUOTED: ", line.cq_review_flags)
		_, request = self.quote(request)
		self.assertEqual([row.code for row in request.review_flags].count("PREVIOUS_REVISION_QUOTED"), 1)

	def test_rerun_updates_the_same_draft(self):
		quotation, request = self.quote(self.run_test_request())
		terms = f"<p>CQTEST intro</p>{quotation.terms}<p>CQTEST outro</p>"
		frappe.db.set_value("Quotation", quotation.name, "terms", terms)
		again, request = self.quote(request, WORKBOOK_WELDS)
		self.assertEqual((again.name, again.docstatus), (quotation.name, 0))
		self.assertEqual(len(again.items), len(quotation.items))
		self.assertEqual(
			get_line_rates(again), get_engine_prices(request, get_snapshot_card(request), WORKBOOK_WELDS)
		)
		self.assertEqual(again.terms.count(START_MARKER), 1)
		self.assertTrue(again.terms.startswith("<p>CQTEST intro</p>"))
		self.assertTrue(again.terms.endswith("<p>CQTEST outro</p>"))
