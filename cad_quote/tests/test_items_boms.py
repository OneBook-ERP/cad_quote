import frappe

from cad_quote.builders.build import build_items_and_boms
from cad_quote.engine.costing import cost_part
from cad_quote.quote_request.rows import get_part_input
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.item_bom_case import (
	HSN_CODE,
	OK_CHUTE,
	TEST_PREFIX,
	ItemBomTestCase,
	count_real_items,
	get_child_boms,
	get_default_bom,
	get_snapshot_card,
	get_test_boms,
	get_test_items,
)

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
DUPLICATE_PAIRS = (("030-005", "040-009"), ("030-006", "040-008"))


class TestItemsAndBoms(ItemBomTestCase):
	def test_bom_custom_fields_exist(self):
		for fieldname in ("cq_content_hash", "cq_request"):
			self.assertTrue(frappe.db.exists("Custom Field", f"BOM-{fieldname}"), fieldname)

	def test_real_ca147_items_are_untouched(self):
		before = count_real_items()
		self.build()
		self.assertEqual(count_real_items(), before)

	def test_items_have_cad_fields_and_rows_link_back(self):
		request, codes = self.build()
		self.assertEqual(len(get_test_items()), 9)
		part = f"{TEST_PREFIX}CA147-180-040-003"
		self.assertEqual(codes[part], f"{part}-B")
		self.assertEqual(codes[OK_CHUTE], f"{OK_CHUTE}-B")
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
		before = (get_test_items(), get_test_boms())
		self.assertEqual(build_items_and_boms(request), codes)
		self.assertEqual(build_items_and_boms(request), codes)
		self.assertEqual((get_test_items(), get_test_boms()), before)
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
		for pair in DUPLICATE_PAIRS:
			first, second = (f"{TEST_PREFIX}CA147-180-{suffix}" for suffix in pair)
			self.assertEqual(hashes[first], hashes[second])
			self.assertNotEqual(codes[first], codes[second])
			self.assertNotEqual(get_default_bom(codes[first]).name, get_default_bom(codes[second]).name)

	def test_changed_weld_override_replaces_only_the_assembly_bom(self):
		request, _ = self.build()
		row = next(row for row in request.assemblies if row.drawing_number == OK_CHUTE)
		old_bom, items, child_boms = row.bom_no, get_test_items(), get_child_boms(request)
		row.weld_override = str(row.weld_length_mm + 100)
		request.save()
		request = self.build_again(request)
		new_bom = next(row.bom_no for row in request.assemblies if row.drawing_number == OK_CHUTE)
		self.assertNotEqual(new_bom, old_bom)
		self.assertEqual(frappe.db.get_value("BOM", old_bom, "docstatus"), 2)
		self.assertEqual(get_default_bom(row.item_code).name, new_bom)
		self.assertEqual((get_test_items(), get_child_boms(request)), (items, child_boms))

	def test_changed_thickness_replaces_part_and_assembly_boms(self):
		request, _ = self.build()
		part = next(row for row in request.parts if get_part_input(row).thickness_mm == 1.2)
		assembly = next(row for row in request.assemblies if row.drawing_number == part.assembly)
		old_part_bom, old_assembly_bom = get_default_bom(part.item_code).name, assembly.bom_no
		items, child_boms = get_test_items(), set(get_child_boms(request))
		part.thickness_override = "1.6"
		request.save()
		request = self.build_again(request)
		new_part_bom = get_default_bom(part.item_code)
		self.assertEqual(new_part_bom.items[0].item_code, "SS304 Sheet 1.6mm")
		for old in (old_part_bom, old_assembly_bom):
			self.assertEqual(frappe.db.get_value("BOM", old, "docstatus"), 2)
		new_assembly_bom = next(row.bom_no for row in request.assemblies if row.name == assembly.name)
		self.assertNotEqual(new_assembly_bom, old_assembly_bom)
		self.assertIn(
			new_part_bom.name, {line.bom_no for line in frappe.get_doc("BOM", new_assembly_bom).items}
		)
		self.assertEqual(get_test_items(), items)
		self.assertEqual(child_boms - set(get_child_boms(request)), {old_part_bom})
		self.assertEqual(frappe.db.get_value("Item", part.item_code, "cq_thickness"), 1.6)
