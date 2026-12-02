from contextlib import contextmanager
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from cad_quote import hooks, install
from cad_quote.setup import custom_fields, seed

ITEM_FIELDS = ("cq_drawing_no", "cq_revision", "cq_geometry_hash", "cq_thickness")
WORKSTATIONS = ("CQ Laser", "CQ Press Brake", "CQ Deburr", "CQ TIG Weld", "CQ Pickling")
OPERATIONS = ("Laser Cutting", "Bending", "Deburring", "TIG Welding", "Pickling")
RAW_MATERIALS = ("SS304 Sheet 1.2mm", "SS304 Sheet 1.6mm")
SETTINGS = "CAD Quote Settings"
IN_STATE = "Output GST In-state - FZN"
OUT_STATE = "Output GST Out-state - FZN"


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

	def test_review_fields_stay_off_the_customer_print(self):
		meta = frappe.get_meta("Quotation Item")
		for fieldname in ("cq_review_flags", "cq_request"):
			with self.subTest(fieldname=fieldname):
				self.assertTrue(meta.get_field(fieldname).print_hide)
		self.assertFalse(frappe.get_meta("Quotation").get_field("cq_tier_table").print_hide)

	def test_custom_fields_belong_to_the_module(self):
		for fields in custom_fields.get_ready_custom_fields().values():
			self.assertEqual({field["module"] for field in fields}, {"CAD Quote"})
		for doctype, fields in custom_fields.CUSTOM_FIELDS.items():
			for field in fields:
				with self.subTest(doctype=doctype, fieldname=field["fieldname"]):
					name = f"{doctype}-{field['fieldname']}"
					self.assertEqual(frappe.db.get_value("Custom Field", name, "module"), "CAD Quote")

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

	def test_tax_templates_fill_only_blank_fields(self):
		values = {"in_state_tax_template": None, "out_of_state_tax_template": "CQTEST kept"}
		with self.patch_settings(values) as set_value, patch.object(frappe, "log_error") as log_error:
			seed.fill_tax_templates()
		set_value.assert_called_once_with(SETTINGS, "in_state_tax_template", IN_STATE)
		log_error.assert_not_called()

	def test_tax_templates_are_found_by_category_and_title(self):
		company = seed.get_default_company()
		self.assertEqual(seed.find_tax_templates(company, "In-State", "Output GST In-state%"), [IN_STATE])
		self.assertEqual(seed.find_tax_templates(company, "Out-State", "Output GST Out-state%"), [OUT_STATE])

	def test_ambiguous_or_missing_tax_templates_stay_blank_and_log_once(self):
		values = dict.fromkeys(("in_state_tax_template", "out_of_state_tax_template"))
		for matches in ([], ["CQTEST one", "CQTEST two"]):
			with (
				self.subTest(matches=matches),
				self.patch_settings(values) as set_value,
				patch.object(seed, "find_tax_templates", return_value=matches),
				patch.object(frappe, "log_error") as log_error,
			):
				seed.fill_tax_templates()
			set_value.assert_not_called()
			log_error.assert_called_once()

	def test_tax_templates_skip_silently_without_company_or_categories(self):
		values = dict.fromkeys(("in_state_tax_template", "out_of_state_tax_template"))
		for target, attribute in ((seed, "get_default_company"), (frappe.db, "exists")):
			with (
				self.subTest(attribute=attribute),
				self.patch_settings(values) as set_value,
				patch.object(target, attribute, return_value=None),
				patch.object(frappe, "log_error") as log_error,
			):
				seed.fill_tax_templates()
			set_value.assert_not_called()
			log_error.assert_not_called()

	def test_migrate_runs_the_seed(self):
		with (
			patch.object(seed, "execute") as execute,
			patch.object(install, "create_cad_quote_custom_fields"),
		):
			install.after_migrate()
		execute.assert_called_once_with()

	def test_seed_before_the_setup_wizard_skips_and_logs(self):
		with (
			patch.object(seed, "has_raw_material_masters", return_value=False),
			patch.object(seed, "get_default_company", return_value=None),
			patch.object(seed, "create_raw_material_item") as create_item,
			patch.object(frappe, "log_error") as log_error,
		):
			seed.execute()
			seed.execute()
		create_item.assert_not_called()
		self.assertEqual(log_error.call_count, 2)
		self.assertIn("run migrate", log_error.call_args.args[1])

	@contextmanager
	def patch_settings(self, values: dict):
		"""Serve CAD Quote Settings tax fields from values and record writes; the real doc is untouched."""
		original = frappe.db.get_single_value

		def get_single_value(doctype, fieldname, *args, **kwargs):
			if doctype == SETTINGS and fieldname in values:
				return values[fieldname]
			return original(doctype, fieldname, *args, **kwargs)

		with (
			patch.object(frappe.db, "get_single_value", side_effect=get_single_value),
			patch.object(frappe.db, "set_single_value") as set_value,
		):
			yield set_value

	def count_masters(self):
		return {
			doctype: frappe.db.count(doctype)
			for doctype in ("Workstation", "Operation", "Item", "Workstation Operating Component")
		}
