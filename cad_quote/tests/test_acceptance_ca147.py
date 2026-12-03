import os

import frappe

from cad_quote import jobs
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.item_bom_case import ITEM_PATTERN, get_test_boms, get_test_items
from cad_quote.tests.quotation_case import QuotationTestCase, get_request_quotations, get_test_quotations

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
CHILD_PART_COUNT = 7
ASSEMBLY_COUNT = 2


class TestAcceptanceCA147(QuotationTestCase):
	"""AC-8: six CA147 files give 9 Items, their BOMs and one draft Quotation; a re-run changes nothing."""

	def test_six_files_give_items_boms_and_one_draft_quotation(self):
		quotation, request = self.quote(self.run_test_request())
		self.assertEqual(len(get_test_items()), CHILD_PART_COUNT + ASSEMBLY_COUNT)
		self.assertEqual(len(get_test_boms()), CHILD_PART_COUNT + ASSEMBLY_COUNT)
		self.assertEqual(get_request_quotations(request.name), [quotation.name])
		self.assertEqual((quotation.docstatus, len(quotation.items)), (0, ASSEMBLY_COUNT))
		self.assertEqual(request.quotation, quotation.name)
		self.assertIn("<table", quotation.cq_tier_table)
		for line in quotation.items:
			self.assertTrue(line.cq_review_flags)
		self.assertTrue(request.review_flags)

		before = get_state(request.name)
		self.assertEqual(request.create_quotation(), quotation.name)
		self.assertEqual(get_state(request.name), before)

	def test_corrupt_step_fails_and_builds_nothing(self):
		request = self.make_request(["CA147-180-031-000B.PDF"])
		self.attach(request, "CA147-180-031-000B.STEP", os.urandom(4096))
		request.save()
		jobs.run_request(request.name)
		request.reload()
		self.assertEqual(request.status, "Failed")
		self.assertTrue(request.error)
		self.assertEqual((len(request.parts), len(request.assemblies)), (0, 0))
		with self.assertRaises(frappe.ValidationError):
			request.create_quotation()
		self.assertEqual((get_test_items(), get_test_boms(), get_test_quotations()), ([], [], []))


def get_state(request_name: str) -> dict:
	"""Names and counts a repeated Create Quotation must leave unchanged."""
	quotations = get_request_quotations(request_name)
	return {
		"items": get_test_items(),
		"boms": get_test_boms(),
		"all_boms": frappe.db.count("BOM", {"item": ["like", ITEM_PATTERN]}),
		"quotations": quotations,
		"lines": [frappe.db.count("Quotation Item", {"parent": name}) for name in quotations],
		"docstatus": [frappe.db.get_value("Quotation", name, "docstatus") for name in quotations],
	}
