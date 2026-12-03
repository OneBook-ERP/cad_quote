from unittest.mock import patch

import frappe
from frappe.utils import get_datetime

from cad_quote.builders.drafts import find_draft_quotation
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.item_bom_case import get_test_boms, get_test_items
from cad_quote.tests.quotation_case import QUOTATION, QuotationTestCase, get_request_quotations

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
SAVEPOINT = "cq_test_quotation_atomicity"


class TestQuotationGuards(QuotationTestCase):
	def test_quotation_fields_exist(self):
		field = frappe.get_meta("CAD Quote Request").get_field("quotation")
		self.assertEqual((field.fieldtype, field.options, field.read_only), ("Link", "Quotation", 1))
		field = frappe.get_meta("Quotation").get_field("cq_tier_table")
		self.assertEqual((field.fieldtype, field.read_only, field.print_hide), ("Text Editor", 1, 0))
		self.assertEqual(frappe.get_meta("Quotation Item").get_field("cq_request").search_index, 1)
		self.assertTrue(frappe.db.has_index("tabQuotation Item", "cq_request_index"))

	def test_request_row_is_locked_before_the_quotation_lookup(self):
		request = self.run_test_request()
		with patch.object(frappe.db, "sql", wraps=frappe.db.sql) as sql:
			request.create_quotation()
		locks = [str(call.args[0]).lower() for call in sql.call_args_list]
		locks = [query for query in locks if "for update" in query]
		self.assertIn("`tabcad quote request`", locks[0])
		first_quotation_lock = next(index for index, query in enumerate(locks) if "`tabquotation`" in query)
		self.assertGreater(first_quotation_lock, 0)

	def test_returned_request_carries_the_link(self):
		request = self.run_test_request()
		name = request.create_quotation()
		self.assertEqual(request.quotation, name)
		request.save()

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
		original = frappe.has_permission

		def deny_bom_submit(doctype=None, ptype="read", *args, **kwargs):
			return (doctype, ptype) != ("BOM", "submit") and original(doctype, ptype, *args, **kwargs)

		with patch.object(frappe, "has_permission", side_effect=deny_bom_submit):
			with self.assertRaisesRegex(frappe.PermissionError, "submit permission on BOM"):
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

	def test_cancelled_link_moves_to_its_draft_amendment(self):
		quotation, request = self.quote(self.run_test_request())
		quotation.submit()
		quotation.cancel()
		with self.assertRaisesRegex(frappe.ValidationError, f"{quotation.name} is already cancelled"):
			request.create_quotation()
		amendment = frappe.copy_doc(quotation)
		amendment.update({"amended_from": quotation.name, "docstatus": 0})
		amendment.insert()
		again, request = self.quote(request)
		self.assertEqual(
			(again.name, request.quotation, again.docstatus), (amendment.name, amendment.name, 0)
		)

	def test_lookup_uses_locking_reads_past_a_stale_snapshot(self):
		quotation, request = self.quote(self.run_test_request())
		with (
			patch.object(frappe.db, "exists", return_value=None),
			patch.object(frappe, "get_all", return_value=[]),
		):
			self.assertEqual(find_draft_quotation(request), quotation.name)
			request.quotation = None
			with patch.object(frappe.db, "sql", wraps=frappe.db.sql) as sql:
				self.assertEqual(find_draft_quotation(request), quotation.name)
		queries = [str(call.args[0]).lower() for call in sql.call_args_list]
		self.assertTrue(queries)
		self.assertTrue(all("for update" in query for query in queries), queries)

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
		frappe.clear_messages()

		def fail(*args, **kwargs):
			frappe.throw("CQTEST place of supply missing")

		with patch("erpnext.selling.doctype.quotation.quotation.Quotation.validate", side_effect=fail):
			with self.assertRaisesRegex(
				frappe.ValidationError,
				f"{request.name}.*Quotation could not be created.*CQTEST place of supply",
			):
				request.create_quotation()
		self.assertEqual(len(frappe.local.message_log), 1)
