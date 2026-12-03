import os
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

from cad_quote import jobs
from cad_quote.tests.base import get_site_fingerprint

DOCTYPE = "CAD Quote Request"
FIXTURES = Path(frappe.get_app_path("cad_quote")).parent / "tests" / "fixtures" / "ca147"
CA147_FILES = tuple(
	f"CA147-180-{number}-000B.{kind}" for number in ("031", "041") for kind in ("PDF", "STEP", "DXF")
)
TEST_CUSTOMER = "CQ-TEST Customer"
QUANTITIES = (1, 5, 10, 25, 50)


class RequestTestCase(IntegrationTestCase):
	"""Creates CQ-TEST requests, files and customer, and removes them, disk copies included."""

	@classmethod
	def setUpClass(cls):
		cls.site_fingerprint = get_site_fingerprint()
		super().setUpClass()

	def setUp(self):
		self.token = frappe.generate_hash(length=8)
		self.created_files = []
		self.request_names = []
		self.customer = make_customer()
		self.addCleanup(self.remove_records)

	def test_class_setup_commits_no_erpnext_test_records(self):
		self.assertEqual(get_site_fingerprint(), self.site_fingerprint)

	def run_ca147(self, file_names=CA147_FILES):
		request = self.make_request(file_names)
		jobs.run_request(request.name)
		request.reload()
		return request

	def make_request(self, file_names):
		request = frappe.get_doc({"doctype": DOCTYPE, "customer": self.customer}).insert()
		self.request_names.append(request.name)
		for file_name in file_names:
			self.attach(request, file_name, (FIXTURES / file_name).read_bytes())
		request.save()
		return request

	def attach(self, request, file_name, content, add_row=True):
		file_doc = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"{self.prefix}{file_name}",
				"content": content,
				"is_private": 1,
				"attached_to_doctype": DOCTYPE,
				"attached_to_name": request.name,
			}
		).insert()
		self.created_files.append((file_doc.name, file_doc.file_url, file_doc.get_full_path()))
		if add_row:
			request.append("files", {"file": file_doc.file_url})
		return file_doc

	@property
	def prefix(self) -> str:
		return f"CQ-TEST-{self.token}-"

	def remove_records(self):
		for name in self.request_names:
			frappe.delete_doc(DOCTYPE, name, force=True, ignore_missing=True)
		for name, file_url, path in self.created_files:
			remove_file(name, file_url, path)
		frappe.delete_doc("Customer", self.customer, force=True, ignore_missing=True)


def make_customer() -> str:
	"""The test customer, created in the first non-group customer group and territory."""
	name = frappe.db.get_value("Customer", {"customer_name": TEST_CUSTOMER})
	if name:
		return name
	customer = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": TEST_CUSTOMER,
			"customer_group": get_leaf("Customer Group"),
			"territory": get_leaf("Territory"),
		}
	).insert()
	return customer.name


def remove_file(name: str, file_url: str, path: str):
	"""Delete a test File and its disk copy unless another File still points at it."""
	frappe.delete_doc("File", name, force=True, ignore_permissions=True, ignore_missing=True)
	if not frappe.db.exists("File", {"file_url": file_url}) and os.path.exists(path):
		os.remove(path)


def get_leaf(doctype: str) -> str:
	name = frappe.db.get_value(doctype, {"is_group": 0}, order_by="lft")
	if not name:
		raise AssertionError(f"no non-group {doctype} on this site")
	return name


def get_markup(card) -> float:
	"""Unit price per rupee of factory cost under the card's markup chain."""
	base = (1 + card.packing_pct) * (1 + card.overhead_pct)
	if card.profit_basis == "on_price":
		return base / (1 - card.profit_pct)
	return base * (1 + card.profit_pct)
