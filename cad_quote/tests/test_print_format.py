import json
import os
from unittest.mock import patch

import erpnext
import frappe
from frappe.utils import fmt_money

from cad_quote.engine.preview.checks import PreviewError
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.quotation_case import QuotationTestCase, make_manual_item

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
PRINT_FORMAT = "CAD Quote - Quotation"
IMAGES = "cad_quote.printing.images"
JINJA = "cad_quote.printing.jinja"
IMAGE_TAG = 'src="data:image/png;base64,'
IMAGE_NAMES = ("isometric", "sheet")


class TestPrintFormat(QuotationTestCase):
	def print_html(self, name: str) -> str:
		return frappe.get_print("Quotation", name, print_format=PRINT_FORMAT, no_letterhead=1)

	def test_cad_quotation_prints_each_design_with_images_tiers_and_revisions(self):
		quotation, request = self.quote(self.run_test_request())
		html = self.print_html(quotation.name)
		self.assertIn(quotation.customer_name, html)
		for row in request.assemblies:
			self.assertIn(row.drawing_number, html)
			self.assertIn(f"Rev {row.revision}", html)
			for prices in json.loads(row.tier_prices).values():
				self.assertIn(fmt_money(prices["quoted_unit_price"], 2), html)
		self.assertGreaterEqual(html.count(IMAGE_TAG), 2 * len(request.assemblies))
		self.assertIn("SS304", html)
		self.assertIn("Confirmed by customer", html)
		self.assertIn(quotation.get_formatted("grand_total"), html)
		self.assertNotIn("WELD_ESTIMATED", html)
		self.assertNotIn(request.name, html)

	def test_images_are_private_item_files_and_a_rerun_reuses_them(self):
		quotation, request = self.quote(self.run_test_request())
		files = get_preview_files(request)
		for row in request.assemblies:
			names = [file.file_name for file in files[row.item_code]]
			self.assertEqual(len(names), len(IMAGE_NAMES))
			for name in IMAGE_NAMES:
				self.assertTrue(any(file_name.startswith(f"{row.item_code}-{name}") for file_name in names))
			self.assertTrue(all(file.is_private for file in files[row.item_code]))
			isometric = next(file for file in files[row.item_code] if "isometric" in file.file_name)
			self.assertEqual(frappe.db.get_value("Item", row.item_code, "image"), isometric.file_url)
		self.assertTrue(all(line.image for line in quotation.items))
		_, request = self.quote(request)
		self.assertEqual(get_preview_files(request), files)

	def test_an_item_image_set_by_the_user_is_kept(self):
		_, request = self.quote(self.run_test_request())
		item_code = request.assemblies[0].item_code
		frappe.db.set_value("Item", item_code, "image", "/files/user-photo.png")
		self.quote(request)
		self.assertEqual(frappe.db.get_value("Item", item_code, "image"), "/files/user-photo.png")

	def test_image_failure_flags_and_still_builds_the_quotation(self):
		broken = PreviewError("renderer broke")
		with (
			patch(f"{IMAGES}.get_assembly_images", side_effect=broken),
			patch(f"{JINJA}.get_assembly_images", side_effect=broken),
		):
			quotation, request = self.quote(self.run_test_request())
			html = self.print_html(quotation.name)
		flags = [row for row in request.review_flags if row.code == "PREVIEW_IMAGE_FAILED"]
		drawing_numbers = sorted(row.drawing_number for row in request.assemblies)
		self.assertEqual(sorted(row.assembly for row in flags), drawing_numbers)
		self.assertEqual({row.severity for row in flags}, {"warn"})
		self.assertIn("renderer broke", flags[0].message)
		self.assertEqual(len(quotation.items), len(request.assemblies))
		self.assertNotIn(IMAGE_TAG, html)
		self.assertIn(request.assemblies[0].drawing_number, html)

	def test_a_quotation_not_made_by_cad_quote_prints_plain_lines(self):
		name = make_plain_quotation(self.customer)
		html = self.print_html(name)
		self.assertIn(make_manual_item(), html)
		self.assertNotIn('class="cq-design"', html)
		self.assertNotIn("Drawing revision confirmation", html)
		self.assertNotIn(IMAGE_TAG, html)

	def test_print_format_ships_as_a_standard_jinja_file(self):
		print_format = frappe.get_doc("Print Format", PRINT_FORMAT)
		self.assertEqual(
			(
				print_format.doc_type,
				print_format.standard,
				print_format.module,
				print_format.print_format_type,
			),
			("Quotation", "Yes", "CAD Quote", "Jinja"),
		)
		self.assertEqual((print_format.custom_format, print_format.disabled), (0, 0))
		folder = frappe.get_module_path("CAD Quote", "Print Format", PRINT_FORMAT)
		self.assertTrue(os.path.exists(os.path.join(folder, frappe.scrub(PRINT_FORMAT) + ".html")))
		methods = frappe.get_hooks("jinja")["methods"]
		self.assertIn("cad_quote.printing.jinja.get_cad_quote_lines", methods)
		self.assertIn("cad_quote.printing.jinja.get_cad_drawing_images", methods)

	def test_the_default_quotation_print_format_is_not_changed(self):
		self.quote(self.run_test_request())
		self.assertNotEqual(frappe.get_meta("Quotation").default_print_format, PRINT_FORMAT)


def get_preview_files(request) -> dict[str, list]:
	"""Preview Files attached to each assembly Item, by item code."""
	return {
		row.item_code: frappe.get_all(
			"File",
			{"attached_to_doctype": "Item", "attached_to_name": row.item_code},
			["name", "file_name", "file_url", "is_private", "content_hash"],
			order_by="file_name",
		)
		for row in request.assemblies
	}


def make_plain_quotation(customer: str) -> str:
	"""A draft Quotation of one hand-made Item, as a user would enter it."""
	company = erpnext.get_default_company()
	quotation = frappe.get_doc(
		{
			"doctype": "Quotation",
			"quotation_to": "Customer",
			"party_name": customer,
			"company": company,
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
			"selling_price_list": "Standard Selling",
			"items": [{"item_code": make_manual_item(), "qty": 2, "rate": 500, "uom": "Nos"}],
		}
	).insert()
	return quotation.name
