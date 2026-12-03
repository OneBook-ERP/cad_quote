import io
import json
import os
from unittest.mock import patch

import erpnext
import frappe
from frappe.core.doctype.file.utils import get_content_hash
from frappe.utils import fmt_money
from PIL import Image

from cad_quote.engine.preview.checks import PreviewError
from cad_quote.printing.images import MARKER, get_data_uri, get_preview_files
from cad_quote.printing.jinja import get_cad_quote_lines
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.quotation_case import QuotationTestCase, get_tax_template, make_manual_item
from cad_quote.tests.request_case import get_leaf

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
PRINT_FORMAT = "CAD Quote - Quotation"
IMAGES = "cad_quote.printing.images"
IMAGE_TAG = 'src="data:image/png;base64,'
IMAGE_NAMES = ("isometric", "sheet")
OTHER_CUSTOMER = "CQ-TEST Kunde Ünïcode Größe ₹"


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
		self.assertEqual(html.count(IMAGE_TAG), 2 * len(request.assemblies))
		self.assertIn("SS304", html)
		self.assertIn("1.2 / 1.6 mm", html)
		self.assertIn("revision and views", html)
		self.assertIn("Confirmed by customer", html)
		self.assertIn(quotation.get_formatted("grand_total"), html)
		self.assertNotIn("WELD_ESTIMATED", html)
		self.assertNotIn(request.name, html)

	def test_previews_are_private_quotation_files_and_items_are_untouched(self):
		quotation, request = self.quote(self.run_test_request())
		files = get_preview_files(quotation.name)
		expected = {(row.item_code, name) for row in request.assemblies for name in IMAGE_NAMES}
		self.assertEqual(set(files), expected)
		for item_files in files.values():
			self.assertEqual(len(item_files), 1)
			stored = frappe.get_doc("File", item_files[0].name)
			self.assertEqual((stored.is_private, stored.attached_to_field), (1, MARKER))
		for row in request.assemblies:
			self.assertFalse(frappe.db.get_value("Item", row.item_code, "image"))
			item_files = {"attached_to_doctype": "Item", "attached_to_name": row.item_code}
			self.assertFalse(frappe.get_all("File", item_files))
		sheet_file = files[(request.assemblies[0].item_code, "sheet")][0].name
		sheet = frappe.get_doc("File", sheet_file).get_content()
		self.assertGreaterEqual(Image.open(io.BytesIO(sheet)).width, 2000)
		self.assertLess(len(sheet), 400_000)
		self.quote(request)
		self.assertEqual(get_preview_files(quotation.name), files)

	def test_another_customers_quotation_of_the_same_items_keeps_each_ones_images(self):
		first, _ = self.quote(self.run_test_request())
		first_images = get_line_images(first)
		first_customer, self.customer = self.customer, make_customer(OTHER_CUSTOMER)
		self.addCleanup(frappe.delete_doc, "Customer", self.customer, force=True, ignore_missing=True)
		other_png = get_png((200, 30, 30))
		with patch(
			f"{IMAGES}.get_assembly_images", return_value={"isometric": other_png, "sheet": other_png}
		):
			second, _ = self.quote(self.run_test_request())
		self.customer = first_customer
		self.assertNotEqual(second.name, first.name)
		self.assertEqual({line.item_code for line in second.items}, {line.item_code for line in first.items})
		self.assertEqual(get_line_images(first), first_images)
		self.assertNotIn(get_data_uri(other_png), str(first_images))
		self.assertIn(get_data_uri(other_png), str(get_line_images(second)))
		self.assertIn(OTHER_CUSTOMER, self.print_html(second.name))

	def test_only_app_marked_files_are_replaced(self):
		quotation, request = self.quote(self.run_test_request())
		item_code = request.assemblies[0].item_code
		user_file = attach_user_file(quotation.name, f"{quotation.name}-{item_code}-isometric.png")
		old = get_preview_files(quotation.name)[(item_code, "isometric")][0].name
		new_png = get_png((10, 120, 10))
		with patch(f"{IMAGES}.get_assembly_images", return_value={"isometric": new_png, "sheet": new_png}):
			self.quote(request)
		self.assertTrue(frappe.db.exists("File", user_file))
		self.assertFalse(frappe.db.exists("File", old))
		replaced = get_preview_files(quotation.name)[(item_code, "isometric")]
		self.assertEqual([file.content_hash for file in replaced], [get_content_hash(new_png)])

	def test_image_failure_flags_and_still_builds_the_quotation(self):
		with patch(f"{IMAGES}.get_assembly_images", side_effect=PreviewError("renderer broke")):
			quotation, request = self.quote(self.run_test_request())
		html = self.print_html(quotation.name)
		flags = [row for row in request.review_flags if row.code == "PREVIEW_IMAGE_FAILED"]
		drawing_numbers = sorted(row.drawing_number for row in request.assemblies)
		self.assertEqual(sorted(row.assembly for row in flags), drawing_numbers)
		self.assertEqual({row.severity for row in flags}, {"warn"})
		self.assertIn("renderer broke", flags[0].message)
		self.assertEqual(len(quotation.items), len(request.assemblies))
		self.assertEqual(get_preview_files(quotation.name), {})
		self.assertNotIn(IMAGE_TAG, html)
		self.assertNotIn("revision and views", html)
		self.assertIn(request.assemblies[0].drawing_number, html)

	def test_a_failed_rerender_keeps_the_previous_previews(self):
		quotation, request = self.quote(self.run_test_request())
		files = get_preview_files(quotation.name)
		with patch(f"{IMAGES}.get_assembly_images", side_effect=PreviewError("renderer broke")):
			_, request = self.quote(request)
		self.assertTrue(any(row.code == "PREVIEW_IMAGE_FAILED" for row in request.review_flags))
		self.assertEqual(get_preview_files(quotation.name), files)

	def test_a_quotation_not_made_by_cad_quote_prints_plain_lines(self):
		html = self.print_html(make_plain_quotation(self.customer))
		self.assertIn(make_manual_item(), html)
		self.assertNotIn('class="cq-design"', html)
		self.assertNotIn("Drawing revision confirmation", html)
		self.assertNotIn(IMAGE_TAG, html)

	def test_many_lines_and_a_non_ascii_customer_render(self):
		customer = make_customer(OTHER_CUSTOMER)
		self.addCleanup(frappe.delete_doc, "Customer", customer, force=True, ignore_missing=True)
		html = self.print_html(make_plain_quotation(customer, lines=12))
		self.assertIn(OTHER_CUSTOMER, html)
		self.assertEqual(html.count(f'<div class="cq-muted">{make_manual_item()}</div>'), 12)

	def test_discount_on_net_total_prints_before_taxes(self):
		quotation = frappe.get_doc("Quotation", make_plain_quotation(self.customer, discount_on="Net Total"))
		sums = get_sums(self.print_html(quotation.name))
		labels = ["Total", "Discount", "Net total", quotation.taxes[0].description, "Grand total"]
		self.assertInOrder(labels, sums)
		self.assertIn(quotation.get_formatted("net_total"), sums)
		taxes = sum(tax.tax_amount for tax in quotation.taxes)
		self.assertAlmostEqual(quotation.net_total + taxes, quotation.grand_total, places=2)

	def test_discount_on_grand_total_prints_after_taxes(self):
		quotation = frappe.get_doc(
			"Quotation", make_plain_quotation(self.customer, discount_on="Grand Total")
		)
		sums = get_sums(self.print_html(quotation.name))
		self.assertInOrder(["Total", quotation.taxes[0].description, "Discount", "Grand total"], sums)
		self.assertNotIn("Net total", sums)
		taxes = sum(tax.tax_amount for tax in quotation.taxes)
		self.assertAlmostEqual(
			quotation.total + taxes - quotation.discount_amount, quotation.grand_total, places=2
		)
		for tax in quotation.taxes:
			self.assertIn(tax.get_formatted("tax_amount", quotation), sums)

	def test_portal_user_and_share_key_can_print_and_guest_cannot(self):
		quotation, _ = self.quote(self.run_test_request())
		key = quotation.get_document_share_key()
		self.addCleanup(frappe.set_user, frappe.session.user)
		self.addCleanup(frappe.form_dict.pop, "key", None)
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			get_cad_quote_lines(quotation)
		with patch("frappe.has_website_permission", return_value=True):
			self.assertTrue(all(line["design"]["images"] for line in get_cad_quote_lines(quotation)))
		frappe.form_dict.key = key
		self.assertTrue(all(line["design"]["images"] for line in get_cad_quote_lines(quotation)))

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

	def assertInOrder(self, labels: list[str], text: str):
		positions = [text.index(f"<td>{label}") for label in labels]
		self.assertEqual(positions, sorted(positions), labels)


def get_line_images(quotation) -> dict:
	return {line["row"].item_code: line["design"]["images"] for line in get_cad_quote_lines(quotation)}


def get_sums(html: str) -> str:
	start = html.index('class="cq-sums"')
	return html[start : html.index("</table>", start)]


def get_png(colour: tuple[int, int, int]) -> bytes:
	buffer = io.BytesIO()
	Image.new("RGB", (8, 8), colour).save(buffer, format="PNG")
	return buffer.getvalue()


def attach_user_file(quotation_name: str, file_name: str) -> str:
	"""A user's own attachment named like a preview, without the app marker."""
	file_doc = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": file_name,
			"content": get_png((0, 0, 200)),
			"is_private": 1,
			"attached_to_doctype": "Quotation",
			"attached_to_name": quotation_name,
		}
	).insert()
	return file_doc.name


def make_customer(customer_name: str) -> str:
	name = frappe.db.get_value("Customer", {"customer_name": customer_name})
	if name:
		return name
	customer = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": customer_name,
			"customer_group": get_leaf("Customer Group"),
			"territory": get_leaf("Territory"),
		}
	).insert()
	return customer.name


def make_plain_quotation(customer: str, lines: int = 1, discount_on: str | None = None) -> str:
	"""A draft Quotation of hand-made Item lines; with a discount it also carries the in-state taxes."""
	company = erpnext.get_default_company()
	quotation = frappe.get_doc(
		{
			"doctype": "Quotation",
			"quotation_to": "Customer",
			"party_name": customer,
			"company": company,
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
			"selling_price_list": "Standard Selling",
			"items": [
				{"item_code": make_manual_item(), "qty": 2, "rate": 500, "uom": "Nos"} for _ in range(lines)
			],
		}
	)
	if discount_on:
		quotation.update({"apply_discount_on": discount_on, "discount_amount": 100})
		quotation.taxes_and_charges = get_tax_template()
		quotation.append_taxes_from_master()
	return quotation.insert().name
