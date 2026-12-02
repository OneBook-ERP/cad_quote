from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from cad_quote import hooks
from cad_quote.setup import custom_fields, seed

ITEM_FIELDS = ("cq_drawing_no", "cq_revision", "cq_geometry_hash", "cq_thickness")
WORKSTATIONS = ("CQ Laser", "CQ Press Brake", "CQ Deburr", "CQ TIG Weld", "CQ Pickling")
OPERATIONS = ("Laser Cutting", "Bending", "Deburring", "TIG Welding", "Pickling")
RAW_MATERIALS = ("SS304 Sheet 1.2mm", "SS304 Sheet 1.6mm")


class TestCustomFields(IntegrationTestCase):
	def test_item_fields_exist_after_migrate(self):
		meta = frappe.get_meta("Item")
		for fieldname in ITEM_FIELDS:
			with self.subTest(fieldname=fieldname):
				self.assertIsNotNone(meta.get_field(fieldname))
		self.assertEqual(meta.get_field("cq_thickness").fieldtype, "Float")

	def test_quotation_item_review_flags(self):
		field = frappe.get_meta("Quotation Item").get_field("cq_review_flags")
		self.assertEqual(field.fieldtype, "Small Text")
		self.assertTrue(field.read_only)

	def test_quotation_item_cq_request_field_exists(self):
		field = frappe.get_meta("Quotation Item").get_field("cq_request")
		self.assertEqual((field.fieldtype, field.options), ("Link", "CAD Quote Request"))
		self.assertTrue(field.read_only)

	def test_creating_twice_changes_nothing(self):
		custom_fields.create_cad_quote_custom_fields()
		before = self.get_cad_quote_custom_fields()
		custom_fields.create_cad_quote_custom_fields()
		self.assertEqual(self.get_cad_quote_custom_fields(), before)

	def test_link_field_waits_for_missing_target(self):
		with patch.object(frappe.db, "exists", return_value=None):
			ready = custom_fields.get_ready_custom_fields()
		fieldnames = [field["fieldname"] for field in ready["Quotation Item"]]
		self.assertNotIn("cq_request", fieldnames)
		self.assertIn("cq_review_flags", fieldnames)

	def test_hooks_wire_install_and_migrate(self):
		self.assertEqual(hooks.after_install, "cad_quote.install.after_install")
		self.assertEqual(hooks.after_migrate, "cad_quote.install.after_migrate")

	def get_cad_quote_custom_fields(self):
		return frappe.get_all(
			"Custom Field", {"fieldname": ["like", "cq\\_%"]}, ["name", "modified"], order_by="name"
		)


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

	def test_raw_materials_wait_for_setup_wizard_masters(self):
		with (
			patch.object(seed, "has_raw_material_masters", return_value=False),
			patch.object(seed, "create_raw_material_item") as create_item,
			patch.object(frappe, "log_error") as log_error,
		):
			seed.create_raw_material_items()
		create_item.assert_not_called()
		log_error.assert_called_once()

	def count_masters(self):
		return {
			doctype: frappe.db.count(doctype)
			for doctype in ("Workstation", "Operation", "Item", "Workstation Operating Component")
		}
