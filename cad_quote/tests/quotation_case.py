from pathlib import Path
from unittest.mock import patch

import erpnext
import frappe

from cad_quote.builders.items import upsert_item
from cad_quote.engine.pipeline import analyze_assembly, group_by_assembly, price_analyses
from cad_quote.printing import images
from cad_quote.tests.item_bom_case import HSN_CODE, ITEM_PATTERN, OK_CHUTE, TEST_PREFIX, ItemBomTestCase
from cad_quote.tests.request_case import FIXTURES

QUOTATION = "cad_quote.builders.quotation"
IMAGES = "cad_quote.printing.images"
TAXES = "cad_quote.builders.taxes"
TAX_TEMPLATE_TITLE = "Output GST In-state"
REJECTION_CHUTE = f"{TEST_PREFIX}CA147-180-031-000"
WORKBOOK_WELDS = {OK_CHUTE: 320, REJECTION_CHUTE: 136}
MANUAL_ITEM = f"{TEST_PREFIX}FREIGHT"


class QuotationTestCase(ItemBomTestCase):
	"""ItemBomTestCase plus mocked tax template settings and removal of every CQTEST- Quotation."""

	def setUp(self):
		self.addCleanup(remove_preview_image_copies)
		super().setUp()
		self.addCleanup(remove_test_quotations)
		self.patch_tax_template(get_tax_template())
		self.patch_drawing_numbers()

	def patch_drawing_numbers(self):
		"""Test rows carry CQTEST- drawing numbers, so the drawing number read from each PDF gets it too."""
		read = images.get_drawing_number
		patcher = patch(
			f"{IMAGES}.get_drawing_number", side_effect=lambda file_doc: f"{TEST_PREFIX}{read(file_doc)}"
		)
		patcher.start()
		self.addCleanup(patcher.stop)

	def patch_tax_template(
		self, template: str | None, in_state: str | None = None, out_of_state: str | None = None
	):
		"""Patch the three CAD Quote Settings tax template fields; the real Settings are never saved."""
		settings = frappe._dict(
			sales_taxes_template=template,
			in_state_tax_template=in_state,
			out_of_state_tax_template=out_of_state,
		)
		patcher = patch(f"{TAXES}.get_tax_settings", return_value=settings)
		patcher.start()
		self.addCleanup(patcher.stop)

	def quote(self, request, welds: dict[str, float] | None = None):
		"""Set weld overrides (repricing on save), create the Quotation and return it with the request."""
		for row in request.assemblies:
			if welds and row.drawing_number in welds:
				row.weld_override = str(welds[row.drawing_number])
		request.save()
		name = request.create_quotation()
		request.reload()
		return frappe.get_doc("Quotation", name), request


def get_tax_template() -> str:
	"""The site's in-state output GST template; a missing one fails loudly rather than skipping."""
	company = erpnext.get_default_company()
	filters = {"title": ["like", f"{TAX_TEMPLATE_TITLE}%"], "company": company}
	name = frappe.db.get_value("Sales Taxes and Charges Template", filters)
	if not name:
		raise AssertionError(f"no '{TAX_TEMPLATE_TITLE}' Sales Taxes and Charges Template for {company}")
	return name


def get_engine_prices(request, card, welds: dict[str, float] | None = None) -> dict[str, float]:
	"""Engine quoted prices at the first quantity for the request's assemblies, in row order."""
	analyses = {}
	for files in group_by_assembly(sorted(FIXTURES.glob("CA147-180-0*"))).values():
		analysis = analyze_assembly(files, card)
		analyses[f"{TEST_PREFIX}{analysis.drawing.drawing_number}"] = analysis
	ordered = {row.drawing_number: analyses[row.drawing_number] for row in request.assemblies}
	unprefixed = {name.removeprefix(TEST_PREFIX): analysis for name, analysis in ordered.items()}
	overrides = {name.removeprefix(TEST_PREFIX): value for name, value in (welds or {}).items()}
	overrides = {name: value for name, value in overrides.items() if name in unprefixed}
	prices = price_analyses(unprefixed, card, request.get_quantities()[0], overrides)
	return {f"{TEST_PREFIX}{name}": price.quoted_unit_price for name, price in prices.items()}


def get_line_rates(quotation) -> dict[str, float]:
	"""Rate of each owned line by drawing number."""
	return {line.item_code.rsplit("-", 1)[0]: line.rate for line in quotation.items if line.cq_request}


def make_manual_item() -> str:
	"""A hand-made sales Item for lines the user adds to a draft."""
	if not frappe.db.exists("Item", MANUAL_ITEM):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": MANUAL_ITEM,
				"item_name": MANUAL_ITEM,
				"item_group": "All Item Groups",
				"stock_uom": "Nos",
				"is_stock_item": 0,
				"is_sales_item": 1,
				"gst_hsn_code": HSN_CODE,
			}
		).insert()
	return MANUAL_ITEM


def make_submitted_quotation(customer: str, revision: str, rate: float) -> str:
	"""A submitted Quotation of the OK chute at another revision."""
	item_code = upsert_item(
		OK_CHUTE, revision, "CQTEST OK chute", None, None, is_assembly=True, hsn_code=HSN_CODE
	)
	company = erpnext.get_default_company()
	quotation = frappe.get_doc(
		{
			"doctype": "Quotation",
			"quotation_to": "Customer",
			"party_name": customer,
			"company": company,
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
			"selling_price_list": "Standard Selling",
			"ignore_pricing_rule": 1,
			"items": [
				{"item_code": item_code, "qty": 1, "rate": rate, "price_list_rate": rate, "uom": "Nos"}
			],
		}
	).insert()
	quotation.submit()
	return quotation.name


def get_test_quotations() -> list[str]:
	return frappe.get_all(
		"Quotation Item",
		{"item_code": ["like", ITEM_PATTERN], "parenttype": "Quotation"},
		pluck="parent",
		distinct=True,
	)


def get_request_quotations(request_name: str) -> list[str]:
	return frappe.get_all(
		"Quotation Item",
		{"cq_request": request_name, "parenttype": "Quotation"},
		pluck="parent",
		distinct=True,
	)


def remove_preview_image_copies():
	"""Disk copies of CQTEST- preview images no File points at; Frappe deletes them only after a commit."""
	for path in Path(frappe.get_site_path("private", "files")).glob(f"*-{TEST_PREFIX}*.png"):
		if not frappe.db.exists("File", {"file_url": f"/private/files/{path.name}"}):
			path.unlink()


def remove_test_quotations():
	"""Cancel submitted CQTEST- Quotations, then delete them all; runs before Items and BOMs go."""
	for name in get_test_quotations():
		if frappe.db.get_value("Quotation", name, "docstatus") == 1:
			frappe.get_doc("Quotation", name).cancel()
		frappe.delete_doc("Quotation", name, force=True)
