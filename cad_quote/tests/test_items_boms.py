import json
from unittest.mock import patch

import frappe

from cad_quote.builders.build import build_items_and_boms
from cad_quote.engine.costing import cost_part
from cad_quote.engine.models import RateCard
from cad_quote.quote_request.rows import get_part_input
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.request_case import RequestTestCase

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
BUILD = "cad_quote.builders.build"
HSN_CODE = "73269099"
INDIA_COMPLIANCE_HSN = "india_compliance.gst_india.doctype.gst_hsn_code.gst_hsn_code"
ITEM_PATTERN = "CA147-%"
OK_CHUTE = "CA147-180-041-000"
DUPLICATE_PAIRS = (("CA147-180-030-005", "CA147-180-040-009"), ("CA147-180-030-006", "CA147-180-040-008"))


class TestItemsAndBoms(RequestTestCase):
	"""Items and BOMs built from a priced CA147 request; removes every CA147 Item and BOM it made."""

	def setUp(self):
		if frappe.db.exists("Item", {"item_code": ["like", ITEM_PATTERN]}):
			self.skipTest("CA147 Items already exist on this site; not touching them")
		super().setUp()
		self.addCleanup(remove_ca147_items)
		self.patch_hsn(HSN_CODE, is_required=True)

	def patch_hsn(self, code: str, is_required: bool):
		for name, value in (("get_default_hsn_code", code), ("is_hsn_required", is_required)):
			patcher = patch(f"{BUILD}.{name}", return_value=value)
			patcher.start()
			self.addCleanup(patcher.stop)

	def build(self):
		request = self.run_ca147()
		self.assertEqual(request.status, "Ready for Review", request.error)
		codes = build_items_and_boms(request)
		request.reload()
		return request, codes

	def test_bom_custom_fields_exist(self):
		for fieldname in ("cq_content_hash", "cq_request"):
			self.assertTrue(frappe.db.exists("Custom Field", f"BOM-{fieldname}"), fieldname)

	def test_items_have_cad_fields_and_rows_link_back(self):
		request, codes = self.build()
		items = get_ca147_items()
		self.assertEqual(len(items), 9)
		self.assertEqual(codes["CA147-180-040-003"], "CA147-180-040-003-B")
		self.assertEqual(codes[OK_CHUTE], "CA147-180-041-000-B")
		for row in request.parts:
			item = frappe.get_doc("Item", row.item_code)
			self.assertEqual((item.cq_drawing_no, item.cq_revision), (row.part_number, row.revision))
			self.assertEqual(item.cq_geometry_hash, row.geometry_hash)
			self.assertEqual(item.cq_thickness, get_part_input(row).thickness_mm)
			self.assertEqual((item.is_stock_item, item.stock_uom, item.gst_hsn_code), (0, "Nos", HSN_CODE))
		for row in request.assemblies:
			self.assertEqual(row.item_code, f"{row.drawing_number}-{row.revision}")
			self.assertEqual(frappe.db.get_value("BOM", row.bom_no, "item"), row.item_code)

	def test_second_build_reuses_items_and_boms(self):
		request, codes = self.build()
		before = (get_ca147_items(), get_ca147_boms())
		self.assertEqual(build_items_and_boms(request), codes)
		self.assertEqual(build_items_and_boms(request), codes)
		self.assertEqual((get_ca147_items(), get_ca147_boms()), before)
		self.assertEqual(len(before[1]), 9)

	def test_child_bom_costs_match_engine(self):
		request, _ = self.build()
		card = get_snapshot_card(request)
		for row in request.parts:
			part = get_part_input(row)
			cost = cost_part(part, card)
			bom = get_default_bom(row.item_code)
			self.assertWithinOnePercent(bom.operating_cost, cost.laser + cost.bending + cost.deburr)
			self.assertWithinOnePercent(bom.raw_material_cost, cost.material)
			self.assertEqual([line.item_code for line in bom.items], [f"SS304 Sheet {part.thickness_mm:g}mm"])
			self.assertEqual(
				[operation.operation for operation in bom.operations],
				["Laser Cutting", "Bending", "Deburring"][: len(bom.operations)],
			)
			self.assertEqual((bom.is_default, bom.is_active, bom.docstatus), (1, 1, 1))

	def test_assembly_bom_has_child_boms_and_weld_and_pickling(self):
		request, _ = self.build()
		card = get_snapshot_card(request)
		for row in request.assemblies:
			bom = frappe.get_doc("BOM", row.bom_no)
			parts = [part for part in request.parts if part.assembly == row.drawing_number]
			self.assertEqual(
				{line.bom_no for line in bom.items}, {get_default_bom(part.item_code).name for part in parts}
			)
			self.assertEqual(
				[operation.operation for operation in bom.operations], ["TIG Welding", "Pickling"]
			)
			expected = row.weld_length_mm * card.weld_rate_per_mm + card.pickling_charge
			self.assertWithinOnePercent(bom.operating_cost, expected)

	def test_duplicate_parts_get_their_own_items(self):
		request, codes = self.build()
		hashes = {row.part_number: row.geometry_hash for row in request.parts}
		for first, second in DUPLICATE_PAIRS:
			self.assertEqual(hashes[first], hashes[second])
			self.assertNotEqual(codes[first], codes[second])
			self.assertNotEqual(get_default_bom(codes[first]).name, get_default_bom(codes[second]).name)

	def test_changed_weld_override_replaces_only_the_assembly_bom(self):
		request, _ = self.build()
		row = next(row for row in request.assemblies if row.drawing_number == OK_CHUTE)
		old_bom, items, child_boms = row.bom_no, get_ca147_items(), get_child_boms(request)
		row.weld_override = str(row.weld_length_mm + 100)
		request.save()
		build_items_and_boms(request)
		request.reload()
		new_bom = next(row.bom_no for row in request.assemblies if row.drawing_number == OK_CHUTE)
		self.assertNotEqual(new_bom, old_bom)
		self.assertEqual(frappe.db.get_value("BOM", old_bom, "docstatus"), 2)
		self.assertEqual(get_default_bom(row.item_code).name, new_bom)
		self.assertEqual((get_ca147_items(), get_child_boms(request)), (items, child_boms))

	def test_only_ready_requests_build(self):
		request = self.make_request([])
		for status in ("Draft", "Queued", "Processing", "Failed"):
			request.db_set("status", status)
			with self.assertRaises(frappe.ValidationError):
				build_items_and_boms(request)
		self.assertEqual(get_ca147_items(), [])

	def test_missing_sheet_item_is_refused(self):
		request = self.run_ca147()
		request.parts[0].thickness_override = "1.5"
		request.save()
		with self.assertRaisesRegex(frappe.ValidationError, "SS304 Sheet 1.5mm"):
			build_items_and_boms(request)
		request.reload()
		flags = [row for row in request.review_flags if row.code == "SHEET_ITEM_MISSING"]
		self.assertEqual(
			[(row.severity, row.part_number) for row in flags], [("error", request.parts[0].part_number)]
		)
		self.assertEqual(get_ca147_items(), [])

	def test_blank_hsn_code_flags_once(self):
		self.patch_hsn("", is_required=False)
		if "india_compliance" in frappe.get_installed_apps():
			patcher = patch(f"{INDIA_COMPLIANCE_HSN}.get_hsn_settings", return_value=(0, (6, 8)))
			patcher.start()
			self.addCleanup(patcher.stop)
		request, _ = self.build()
		build_items_and_boms(request)
		request.reload()
		flags = [row for row in request.review_flags if row.code == "HSN_MISSING"]
		self.assertEqual([row.severity for row in flags], ["warn"])
		self.assertFalse(frappe.db.get_value("Item", request.assemblies[0].item_code, "gst_hsn_code"))

	def test_set_hsn_code_adds_no_flag(self):
		request, _ = self.build()
		self.assertNotIn("HSN_MISSING", [row.code for row in request.review_flags])

	def test_blank_hsn_code_is_refused_when_gst_requires_it(self):
		self.patch_hsn("", is_required=True)
		request = self.run_ca147()
		with self.assertRaisesRegex(frappe.ValidationError, "Default HSN Code"):
			build_items_and_boms(request)

	def assertWithinOnePercent(self, actual: float, expected: float):
		self.assertLessEqual(abs(actual - expected), 0.01 * expected, f"{actual} vs {expected}")


def get_snapshot_card(request) -> RateCard:
	return RateCard(**json.loads(request.rate_card_snapshot))


def get_default_bom(item_code: str):
	return frappe.get_doc("BOM", frappe.db.get_value("Item", item_code, "default_bom"))


def get_child_boms(request) -> list[str]:
	return sorted(get_default_bom(row.item_code).name for row in request.parts)


def get_ca147_items() -> list[str]:
	return frappe.get_all("Item", {"item_code": ["like", ITEM_PATTERN]}, pluck="name", order_by="name")


def get_ca147_boms() -> list[str]:
	return frappe.get_all(
		"BOM", {"item": ["like", ITEM_PATTERN], "docstatus": 1}, pluck="name", order_by="name"
	)


def remove_ca147_items():
	"""Cancel newest BOMs first so parents go before children, then delete BOMs and Items."""
	boms = frappe.get_all(
		"BOM", {"item": ["like", ITEM_PATTERN]}, ["name", "docstatus"], order_by="creation desc"
	)
	for bom in boms:
		if bom.docstatus == 1:
			frappe.get_doc("BOM", bom.name).cancel()
	for bom in boms:
		frappe.delete_doc("BOM", bom.name, force=True)
	for item_code in get_ca147_items():
		frappe.delete_doc("Item", item_code, force=True)
