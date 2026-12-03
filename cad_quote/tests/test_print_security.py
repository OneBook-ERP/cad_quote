import json
from unittest.mock import patch

import frappe
from frappe.www.printview import get_html_and_style

from cad_quote.printing.jinja import get_cad_drawing_images
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.quotation_case import QuotationTestCase

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
PRINT_FORMAT = "CAD Quote - Quotation"
IMAGE_TAG = 'src="data:image/png;base64,'
PRINTER = "cq-test-own-quotations@example.com"


class TestPrintSecurity(QuotationTestCase):
	"""A desk user who may read only Quotations they own, printing a Quotation posted as JSON."""

	def setUp(self):
		super().setUp()
		self.make_printer()
		patcher = patch("frappe.permissions.has_controller_permissions", side_effect=allow_own_documents)
		patcher.start()
		self.addCleanup(patcher.stop)
		self.addCleanup(frappe.set_user, frappe.session.user)

	def test_a_posted_copy_of_another_users_quotation_prints_no_previews(self):
		quotation, _ = self.quote(self.run_test_request())
		frappe.set_user(PRINTER)
		with self.assertRaises(frappe.PermissionError):
			frappe.get_print("Quotation", quotation.name, print_format=PRINT_FORMAT, no_letterhead=1)
		posted = json.dumps(dict(quotation.as_dict(), owner=PRINTER), default=str)
		with self.assertRaises((frappe.PermissionError, frappe.PrintFormatError)) as raised:
			get_html_and_style(posted, print_format=PRINT_FORMAT, no_letterhead=1)
		self.assertNotIn("data:image", str(raised.exception))
		crafted = frappe.get_doc(dict(quotation.as_dict(), owner=PRINTER))
		with self.assertRaises(frappe.PermissionError):
			get_cad_drawing_images(crafted, quotation.items[0].item_code)

	def test_an_unsaved_quotation_prints_without_previews(self):
		quotation, _ = self.quote(self.run_test_request())
		values = quotation.as_dict(no_default_fields=True)
		posted = json.dumps(dict(values, doctype="Quotation", owner=PRINTER), default=str)
		frappe.set_user(PRINTER)
		html = get_html_and_style(posted, print_format=PRINT_FORMAT, no_letterhead=1)["html"]
		self.assertIn(quotation.items[0].item_code, html)
		self.assertNotIn(IMAGE_TAG, html)

	def test_the_owner_still_prints_previews(self):
		quotation, _ = self.quote(self.run_test_request())
		frappe.db.set_value("Quotation", quotation.name, "owner", PRINTER)
		frappe.set_user(PRINTER)
		html = frappe.get_print("Quotation", quotation.name, print_format=PRINT_FORMAT, no_letterhead=1)
		self.assertEqual(html.count(IMAGE_TAG), 2 * len(quotation.items))

	def make_printer(self):
		if not frappe.db.exists("User", PRINTER):
			user = frappe.get_doc(
				{
					"doctype": "User",
					"email": PRINTER,
					"first_name": "CQ-TEST Printer",
					"send_welcome_email": 0,
				}
			).insert(ignore_permissions=True)
			user.add_roles("Sales User")
		self.addCleanup(frappe.delete_doc, "User", PRINTER, force=True, ignore_missing=True)


def allow_own_documents(doc, ptype, user=None, debug=False) -> bool:
	"""The printer reads only Quotations they own, like an `if_owner` permission rule."""
	user = user or frappe.session.user
	return user != PRINTER or doc.doctype != "Quotation" or doc.owner == user
