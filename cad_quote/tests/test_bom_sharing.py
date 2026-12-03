from dataclasses import replace
from unittest.mock import patch

import frappe

from cad_quote.cad_quote.doctype.cad_quote_settings.cad_quote_settings import get_rate_card
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.item_bom_case import get_child_boms, get_default_bom
from cad_quote.tests.quotation_case import REJECTION_CHUTE, QuotationTestCase
from cad_quote.tests.request_case import CA147_FILES

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
REJECTION_FILES = [name for name in CA147_FILES if "-031-" in name]


class TestBomSharing(QuotationTestCase):
	def test_boms_of_another_request_stay_active(self):
		first, _ = self.build()
		first_assembly_boms = {row.drawing_number: row.bom_no for row in first.assemblies}
		first_part_boms = get_child_boms(first)
		dearer = replace(get_rate_card(), material_rate=get_rate_card().material_rate + 40)
		with patch("cad_quote.jobs.get_rate_card", return_value=dearer):
			second = self.run_test_request(REJECTION_FILES)
		quotation, second = self.quote(second)
		self.assertEqual(quotation.docstatus, 0)
		for name in [*first_assembly_boms.values(), *first_part_boms]:
			self.assertEqual(frappe.db.get_value("BOM", name, ["docstatus", "is_active"]), (1, 1), name)
		new_bom = second.assemblies[0].bom_no
		self.assertNotEqual(new_bom, first_assembly_boms[REJECTION_CHUTE])
		self.assertEqual(get_default_bom(second.assemblies[0].item_code).name, new_bom)
		kept = [row.message for row in second.review_flags if row.code == "BOM_KEPT"]
		self.assertTrue(any(first_assembly_boms[REJECTION_CHUTE] in message for message in kept), kept)
		first.reload()
		self.assertEqual({row.drawing_number: row.bom_no for row in first.assemblies}, first_assembly_boms)

	def test_own_unused_bom_is_still_replaced(self):
		_, request = self.quote(self.run_test_request())
		old = request.assemblies[0].bom_no
		request.assemblies[0].weld_override = str(request.assemblies[0].weld_length_mm + 50)
		_, request = self.quote(request)
		self.assertEqual(frappe.db.get_value("BOM", old, "docstatus"), 2)
		self.assertNotIn("BOM_KEPT", [row.code for row in request.review_flags])
