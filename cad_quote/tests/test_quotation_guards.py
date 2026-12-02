from unittest.mock import patch

import frappe
from frappe.utils import get_datetime

from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.item_bom_case import get_test_boms, get_test_items
from cad_quote.tests.quotation_case import QUOTATION, QuotationTestCase, get_request_quotations

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
SAVEPOINT = "cq_test_quotation_atomicity"


class TestQuotationGuards(QuotationTestCase):
	def test_quotation_field_exists(self):
		field = frappe.get_meta("CAD Quote Request").get_field("quotation")
		self.assertEqual((field.fieldtype, field.options, field.read_only), ("Link", "Quotation", 1))

	def test_failed_request_creates_nothing(self):
		request = self.make_request([])
		request.db_set("status", "Failed")
		with self.assertRaises(frappe.ValidationError):
			request.create_quotation()
		self.assertEqual(get_request_quotations(request.name), [])
		self.assertEqual(get_test_items(), [])

	def test_error_flag_blocks_the_quotation(self):
		request = self.run_test_request()
		request.append("review_flags", {"code": "CQ_TEST", "severity": "error", "message": "test"})
		request.save()
		with self.assertRaisesRegex(frappe.ValidationError, "CQ_TEST"):
			request.create_quotation()
		self.assertEqual((get_request_quotations(request.name), get_test_items()), ([], []))

	def test_missing_permission_is_refused(self):
		request = self.run_test_request()
		with patch.object(frappe, "has_permission", return_value=False):
			with self.assertRaises(frappe.PermissionError):
				request.create_quotation()
		self.assertEqual((get_request_quotations(request.name), get_test_items()), ([], []))

	def test_submitted_quotation_is_never_modified(self):
		quotation, request = self.quote(self.run_test_request())
		quotation.submit()
		with self.assertRaisesRegex(frappe.ValidationError, f"{quotation.name} is already submitted"):
			request.create_quotation()
		self.assertEqual(get_request_quotations(request.name), [quotation.name])
		modified = frappe.db.get_value("Quotation", quotation.name, "modified")
		self.assertEqual(modified, get_datetime(quotation.modified))

	def test_failure_inside_upsert_rolls_back_items_and_boms(self):
		request = self.run_test_request()
		frappe.db.savepoint(SAVEPOINT)
		with (
			patch(f"{QUOTATION}.set_quotation_items", side_effect=RuntimeError("CQTEST boom")),
			patch.object(frappe.db, "commit") as commit,
		):
			with self.assertRaisesRegex(RuntimeError, "CQTEST boom"):
				request.create_quotation()
		commit.assert_not_called()
		self.assertEqual(len(get_test_items()), 9)
		frappe.db.rollback(save_point=SAVEPOINT)
		self.assertEqual((get_test_items(), get_test_boms()), ([], []))
		self.assertEqual(get_request_quotations(request.name), [])

	def test_validation_error_names_the_request(self):
		request = self.run_test_request()
		error = frappe.ValidationError("CQTEST place of supply missing")
		with patch("erpnext.selling.doctype.quotation.quotation.Quotation.validate", side_effect=error):
			with self.assertRaisesRegex(
				frappe.ValidationError,
				f"{request.name}.*Quotation could not be created.*CQTEST place of supply",
			):
				request.create_quotation()
