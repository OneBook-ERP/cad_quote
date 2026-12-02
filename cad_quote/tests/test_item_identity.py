import frappe

from cad_quote.builders.build import build_items_and_boms
from cad_quote.builders.items import get_assembly_fingerprint
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.quotation_case import QuotationTestCase
from cad_quote.tests.request_case import get_leaf

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
OTHER_CUSTOMER = "CQ-TEST Other Customer"
OTHER_TEXT = "CQTEST another customer's name"


class TestItemIdentity(QuotationTestCase):
	def test_items_record_customer_and_assembly_geometry(self):
		request, _ = self.build()
		for row in request.assemblies:
			parts = [part for part in request.parts if part.assembly == row.drawing_number]
			item = frappe.db.get_value("Item", row.item_code, ["cq_geometry_hash", "cq_customer"])
			self.assertEqual(item, (get_assembly_fingerprint(parts), request.customer))

	def test_changed_geometry_is_refused_without_overwrite(self):
		request, _ = self.build()
		item_code = request.parts[0].item_code
		frappe.db.set_value("Item", item_code, "cq_geometry_hash", "CQTEST-other-geometry")
		with self.assertRaisesRegex(frappe.ValidationError, "ITEM_GEOMETRY_CHANGED"):
			build_items_and_boms(request)
		self.assertEqual(frappe.db.get_value("Item", item_code, "cq_geometry_hash"), "CQTEST-other-geometry")
		request.reload()
		flags = [
			(row.severity, row.part_number)
			for row in request.review_flags
			if row.code == "ITEM_GEOMETRY_CHANGED"
		]
		self.assertEqual(flags, [("error", request.parts[0].part_number)])

	def test_item_of_another_customer_keeps_its_name_off_the_line(self):
		quotation, request = self.quote(self.run_test_request())
		first_customer = request.customer
		for row in request.assemblies:
			frappe.db.set_value("Item", row.item_code, {"item_name": OTHER_TEXT, "description": OTHER_TEXT})
		request.db_set("customer", self.make_other_customer())
		quotation, request = self.quote(request)
		for line in quotation.items:
			row = next(row for row in request.assemblies if row.item_code == line.item_code)
			self.assertEqual((line.item_name, line.description), (row.description, row.description))
			self.assertEqual(frappe.db.get_value("Item", line.item_code, "item_name"), OTHER_TEXT)
			self.assertEqual(frappe.db.get_value("Item", line.item_code, "cq_customer"), first_customer)
		flags = [row for row in request.review_flags if row.code == "ITEM_SHARED_ACROSS_CUSTOMERS"]
		self.assertEqual(len(flags), 9)
		self.assertEqual({row.severity for row in flags}, {"warn"})

	def make_other_customer(self) -> str:
		customer = frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": OTHER_CUSTOMER,
				"customer_group": get_leaf("Customer Group"),
				"territory": get_leaf("Territory"),
			}
		).insert()
		self.addCleanup(frappe.delete_doc, "Customer", customer.name, force=True, ignore_missing=True)
		return customer.name
