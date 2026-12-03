from unittest.mock import patch

import erpnext
import frappe

from cad_quote.builders.boms import is_operations_enabled
from cad_quote.builders.build import build_items_and_boms
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.item_bom_case import (
	BUILD,
	HSN_CODE,
	TEST_PREFIX,
	ItemBomTestCase,
	get_default_bom,
	get_test_items,
)

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
INDIA_COMPLIANCE_HSN = "india_compliance.gst_india.doctype.gst_hsn_code.gst_hsn_code"
SETTINGS = "CAD Quote Settings"


class TestItemBomGuards(ItemBomTestCase):
	def test_only_ready_requests_build(self):
		request = self.make_request([])
		for status in ("Draft", "Queued", "Processing", "Failed"):
			request.db_set("status", status)
			with self.assertRaises(frappe.ValidationError):
				build_items_and_boms(request)
		self.assertEqual(get_test_items(), [])

	def test_error_flag_blocks_the_build(self):
		request = self.run_test_request()
		request.append("review_flags", {"code": "CQ_TEST", "severity": "error", "message": "test"})
		request.save()
		self.assertEqual(request.status, "Ready for Review")
		with self.assertRaisesRegex(frappe.ValidationError, "CQ_TEST"):
			build_items_and_boms(request)
		self.assertEqual(get_test_items(), [])

	def test_unpriced_assembly_blocks_the_build(self):
		request = self.run_test_request()
		frappe.db.set_value("CAD Quote Assembly", request.assemblies[0].name, "unit_price", 0)
		with self.assertRaisesRegex(frappe.ValidationError, "Price every assembly"):
			build_items_and_boms(request)
		self.assertEqual(get_test_items(), [])

	def test_disabled_operations_setting_blocks_the_build(self):
		request = self.run_test_request()
		with patch(f"{BUILD}.is_operations_enabled", return_value=False):
			with self.assertRaisesRegex(frappe.ValidationError, "Enable Operations & Job Cards"):
				build_items_and_boms(request)
		self.assertEqual(get_test_items(), [])

	def test_operations_setting_is_read_only_where_erpnext_has_it(self):
		meta = frappe.get_meta("Manufacturing Settings")
		with patch.object(meta, "has_field", return_value=False):
			self.assertTrue(is_operations_enabled())
		with patch.object(meta, "has_field", return_value=True):
			for value, expected in ((0, False), (1, True)):
				with patch.object(frappe, "get_single_value", return_value=value):
					self.assertEqual(is_operations_enabled(), expected)

	def test_missing_sheet_item_is_refused_until_corrected(self):
		request = self.run_test_request()
		request.parts[0].thickness_override = "1.5"
		request.save()
		with self.assertRaisesRegex(frappe.ValidationError, "SS304 Sheet 1.5mm"):
			build_items_and_boms(request)
		request.reload()
		flags = [row for row in request.review_flags if row.code == "SHEET_ITEM_MISSING"]
		self.assertEqual(
			[(row.severity, row.part_number) for row in flags], [("warn", request.parts[0].part_number)]
		)
		self.assertEqual(get_test_items(), [])
		request.parts[0].thickness_override = ""
		request.save()
		self.assertEqual(request.status, "Ready for Review", request.error)
		self.assertTrue(all(row.unit_price for row in request.assemblies))
		self.assertNotIn("SHEET_ITEM_MISSING", [row.code for row in request.review_flags])
		build_items_and_boms(request)
		self.assertEqual(len(get_test_items()), 9)

	def test_part_bom_used_by_another_bom_is_kept(self):
		request, _ = self.build()
		part = request.parts[0]
		part_bom = get_default_bom(part.item_code).name
		parent_bom = make_manual_parent_bom(part.item_code, part_bom)
		part.bends_override = str(part.bends + 1)
		request.save()
		request = self.build_again(request)
		self.assertEqual(frappe.db.get_value("BOM", part_bom, ["docstatus", "is_active"]), (1, 1))
		self.assertNotEqual(get_default_bom(part.item_code).name, part_bom)
		kept = [row.message for row in request.review_flags if row.code == "BOM_KEPT"]
		self.assertEqual(len(kept), 1)
		self.assertIn(part_bom, kept[0])
		self.assertIn(parent_bom, kept[0])

	def test_blank_hsn_code_flags_once(self):
		self.patch_hsn("", is_required=False)
		if "india_compliance" in frappe.get_installed_apps():
			patcher = patch(f"{INDIA_COMPLIANCE_HSN}.get_hsn_settings", return_value=(0, (6, 8)))
			patcher.start()
			self.addCleanup(patcher.stop)
		request, _ = self.build()
		request = self.build_again(request)
		flags = [row for row in request.review_flags if row.code == "HSN_MISSING"]
		self.assertEqual([row.severity for row in flags], ["warn"])
		self.assertFalse(frappe.db.get_value("Item", request.assemblies[0].item_code, "gst_hsn_code"))

	def test_set_hsn_code_adds_no_flag(self):
		request, _ = self.build()
		self.assertNotIn("HSN_MISSING", [row.code for row in request.review_flags])

	def test_blank_hsn_code_is_refused_when_gst_requires_it(self):
		self.patch_hsn("", is_required=True)
		request = self.run_test_request()
		with patch(f"{BUILD}.get_item_group_hsn_code", return_value=None):
			with self.assertRaisesRegex(frappe.ValidationError, "Default HSN Code"):
				build_items_and_boms(request)

	def test_settings_hsn_code_is_validated(self):
		settings = frappe.get_doc(frappe.get_single(SETTINGS).as_dict())
		settings.default_hsn_code = "CQ-TEST-NOPE"
		with patch.object(frappe, "get_installed_apps", return_value=["frappe", "india_compliance"]):
			with patch.object(frappe.db, "exists", return_value=None):
				with self.assertRaisesRegex(frappe.ValidationError, "not a GST HSN Code"):
					settings.validate_hsn_code()
		with patch.object(frappe, "get_installed_apps", return_value=["frappe"]):
			settings.validate_hsn_code()
		if "india_compliance" in frappe.get_installed_apps():
			settings.default_hsn_code = f" {HSN_CODE} "
			settings.validate_hsn_code()
			self.assertEqual(settings.default_hsn_code, HSN_CODE)


def make_manual_parent_bom(item_code: str, bom_no: str) -> str:
	"""A hand-made BOM of a CQTEST- parent Item that uses the given part BOM."""
	parent = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": f"{TEST_PREFIX}MANUAL-PARENT",
			"item_name": f"{TEST_PREFIX}MANUAL-PARENT",
			"item_group": "All Item Groups",
			"stock_uom": "Nos",
			"is_stock_item": 0,
			"is_sales_item": 0,
		}
	).insert()
	company = erpnext.get_default_company()
	bom = frappe.get_doc(
		{
			"doctype": "BOM",
			"item": parent.name,
			"company": company,
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
			"quantity": 1,
			"items": [{"item_code": item_code, "qty": 1, "rate": 1, "bom_no": bom_no}],
		}
	).insert()
	bom.submit()
	return bom.name
