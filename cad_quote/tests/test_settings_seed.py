import frappe
from frappe.tests import IntegrationTestCase

from cad_quote.setup import seed
from cad_quote.setup.custom_fields import create_cad_quote_custom_fields

ITEM_FIELDS = ("cq_drawing_no", "cq_revision", "cq_geometry_hash", "cq_thickness")
WORKSTATIONS = ("CQ Laser", "CQ Press Brake", "CQ Deburr", "CQ TIG Weld", "CQ Pickling")
OPERATIONS = ("Laser Cutting", "Bending", "Deburring", "TIG Welding", "Pickling")
RAW_MATERIALS = ("SS304 Sheet 1.2mm", "SS304 Sheet 1.6mm")


class TestCustomFields(IntegrationTestCase):
	def test_item_fields_exist(self):
		create_cad_quote_custom_fields()
		meta = frappe.get_meta("Item")
		for fieldname in ITEM_FIELDS:
			with self.subTest(fieldname=fieldname):
				self.assertIsNotNone(meta.get_field(fieldname))
		self.assertEqual(meta.get_field("cq_thickness").fieldtype, "Float")

	def test_quotation_item_review_flags(self):
		field = frappe.get_meta("Quotation Item").get_field("cq_review_flags")
		self.assertEqual(field.fieldtype, "Small Text")
		self.assertTrue(field.read_only)


class TestSeed(IntegrationTestCase):
	def test_seed_creates_masters(self):
		seed.execute()
		for name in WORKSTATIONS:
			with self.subTest(workstation=name):
				self.assertGreater(frappe.db.get_value("Workstation", name, "hour_rate"), 0)
		for name in OPERATIONS:
			with self.subTest(operation=name):
				self.assertTrue(frappe.db.get_value("Operation", name, "workstation"))
		for name in RAW_MATERIALS:
			with self.subTest(item=name):
				item = frappe.get_doc("Item", name)
				self.assertEqual(item.stock_uom, "Kg")
				self.assertEqual(item.item_group, "Raw Material")
				self.assertEqual(item.is_stock_item, 0)

	def test_second_seed_creates_nothing(self):
		seed.execute()
		before = self.count_masters()
		seed.execute()
		self.assertEqual(self.count_masters(), before)

	def count_masters(self):
		return {
			doctype: frappe.db.count(doctype)
			for doctype in ("Workstation", "Operation", "Item", "Workstation Operating Component")
		}
