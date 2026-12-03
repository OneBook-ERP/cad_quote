import json
from unittest.mock import patch

import frappe

from cad_quote.builders.build import build_items_and_boms
from cad_quote.engine.models import RateCard
from cad_quote.tests.request_case import CA147_FILES, RequestTestCase

BUILD = "cad_quote.builders.build"
HSN_CODE = "73269099"
TEST_PREFIX = "CQTEST-"
ITEM_PATTERN = f"{TEST_PREFIX}%"
REAL_ITEM_PATTERN = "CA147-%"
OK_CHUTE = f"{TEST_PREFIX}CA147-180-041-000"


class ItemBomTestCase(RequestTestCase):
	"""Builds from a CA147 request whose rows are renamed to CQTEST-…, so real CA147 Items are never touched."""

	@classmethod
	def setUpClass(cls):
		cls.real_item_count = count_real_items()
		super().setUpClass()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		if count_real_items() != cls.real_item_count:
			raise AssertionError(f"{cls.__name__} changed the number of real {REAL_ITEM_PATTERN} Items")

	def setUp(self):
		super().setUp()
		self.addCleanup(remove_test_items)
		self.patch_hsn(HSN_CODE, is_required=True)

	def patch_hsn(self, code: str, is_required: bool):
		for name, value in (("get_default_hsn_code", code), ("is_hsn_required", is_required)):
			patcher = patch(f"{BUILD}.{name}", return_value=value)
			patcher.start()
			self.addCleanup(patcher.stop)

	def run_test_request(self, file_names=CA147_FILES):
		"""A priced CA147 request with part and drawing numbers prefixed by CQTEST-."""
		request = self.run_ca147(file_names)
		self.assertEqual(request.status, "Ready for Review", request.error)
		for row in request.parts:
			values = {"part_number": prefixed(row.part_number), "assembly": prefixed(row.assembly)}
			values["duplicate_of"] = prefixed(row.duplicate_of) if row.duplicate_of else None
			frappe.db.set_value("CAD Quote Part", row.name, values)
		for row in request.assemblies:
			frappe.db.set_value(
				"CAD Quote Assembly", row.name, "drawing_number", prefixed(row.drawing_number)
			)
		for row in request.review_flags:
			values = {"part_number": prefixed(row.part_number), "assembly": prefixed(row.assembly)}
			frappe.db.set_value("CAD Quote Flag", row.name, values)
		request.reload()
		return request

	def build(self):
		request = self.run_test_request()
		codes = build_items_and_boms(request)
		request.reload()
		return request, codes

	def build_again(self, request):
		build_items_and_boms(request)
		request.reload()
		return request

	def assertWithinOnePercent(self, actual: float, expected: float):
		self.assertLessEqual(abs(actual - expected), 0.01 * expected, f"{actual} vs {expected}")


def prefixed(value: str | None) -> str | None:
	return f"{TEST_PREFIX}{value}" if value else value


def get_snapshot_card(request) -> RateCard:
	return RateCard(**json.loads(request.rate_card_snapshot))


def get_default_bom(item_code: str):
	return frappe.get_doc("BOM", frappe.db.get_value("Item", item_code, "default_bom"))


def get_child_boms(request) -> list[str]:
	return sorted(get_default_bom(row.item_code).name for row in request.parts)


def get_test_items() -> list[str]:
	return frappe.get_all("Item", {"item_code": ["like", ITEM_PATTERN]}, pluck="name", order_by="name")


def get_test_boms() -> list[str]:
	return frappe.get_all(
		"BOM", {"item": ["like", ITEM_PATTERN], "docstatus": 1}, pluck="name", order_by="name"
	)


def count_real_items() -> int:
	return frappe.db.count("Item", {"item_code": ["like", REAL_ITEM_PATTERN]})


def remove_test_items():
	"""Cancel newest BOMs first so parents go before children, then delete BOMs and Items."""
	boms = frappe.get_all(
		"BOM", {"item": ["like", ITEM_PATTERN]}, ["name", "docstatus"], order_by="creation desc"
	)
	for bom in boms:
		if bom.docstatus == 1:
			frappe.get_doc("BOM", bom.name).cancel()
	for bom in boms:
		frappe.delete_doc("BOM", bom.name, force=True)
	for item_code in get_test_items():
		frappe.delete_doc("Item", item_code, force=True)
