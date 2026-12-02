import json
import os
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from cad_quote import jobs
from cad_quote.engine.models import RateCard
from cad_quote.engine.pipeline import analyze_assembly, group_by_assembly, price_analyses
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES, get_site_fingerprint

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES

FIXTURES = Path(frappe.get_app_path("cad_quote")).parent / "tests" / "fixtures" / "ca147"
CA147_FILES = tuple(
	f"CA147-180-{number}-000B.{kind}" for number in ("031", "041") for kind in ("PDF", "STEP", "DXF")
)
TEST_CUSTOMER = "CQ-TEST Customer"
QUANTITIES = (1, 5, 10, 25, 50)


class TestCADQuoteRequest(IntegrationTestCase):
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

	def test_quantities_default_from_settings(self):
		request = self.make_request([])
		self.assertEqual(request.quantities, "1,5,10,25,50")
		self.assertEqual(request.status, "Draft")
		self.assertTrue(request.name.startswith("CQR-"))

	def test_bad_quantities_are_refused(self):
		request = self.make_request([])
		request.quantities = "1,ten"
		with self.assertRaises(frappe.ValidationError):
			request.save()

	def test_generate_without_files_is_refused(self):
		request = self.make_request([])
		with patch.object(frappe, "enqueue") as enqueue, self.assertRaises(frappe.ValidationError):
			request.generate()
		enqueue.assert_not_called()

	def test_file_kind_is_derived_from_extension(self):
		request = self.make_request(["CA147-180-031-000B.PDF", "CA147-180-031-000B.STEP"])
		self.assertEqual([row.kind for row in request.files], ["PDF", "STEP"])

	def test_generate_enqueues_once(self):
		request = self.make_request(["CA147-180-031-000B.PDF"])
		with patch.object(frappe, "enqueue") as enqueue:
			request.generate()
			request.reload()
			request.generate()
		enqueue.assert_called_once()
		self.assertEqual(enqueue.call_args.args, ("cad_quote.jobs.run_request",))
		options = enqueue.call_args.kwargs
		self.assertEqual(options["queue"], "long")
		self.assertEqual(options["request_name"], request.name)
		self.assertEqual(options["job_id"], f"cad_quote:{request.name}")
		self.assertTrue(options["deduplicate"])
		self.assertTrue(options["enqueue_after_commit"])
		self.assertEqual(frappe.db.get_value("CAD Quote Request", request.name, "status"), "Queued")

	def test_run_request_on_ca147(self):
		request = self.run_ca147()
		self.assertEqual(request.status, "Ready for Review", request.error)
		self.assertEqual(len(request.assemblies), 2)
		self.assertEqual(len(request.parts), 7)
		duplicates = {
			(row.part_number[-7:], row.duplicate_of[-7:]) for row in request.parts if row.duplicate_of
		}
		self.assertEqual(
			{frozenset(pair) for pair in duplicates},
			{frozenset({"030-005", "040-009"}), frozenset({"030-006", "040-008"})},
		)
		self.assertIn("WELD_ESTIMATED", [row.code for row in request.review_flags])
		self.assertIn("DUPLICATE_SHARED_SETUP", [row.code for row in request.review_flags])
		for row in request.assemblies:
			self.assertEqual(sorted(json.loads(row.tier_prices)), sorted(map(str, QUANTITIES)))
			self.assertGreater(row.quoted_unit_price, 0)
			self.assertEqual(row.weld_confidence, "estimated")
		self.assertTrue(all(row.part_cost > 0 for row in request.parts))
		self.assertEqual(json.loads(request.rate_card_snapshot)["setup_charge"], 200.0)
		self.assertTrue(request.generated_on)
		self.assertFalse(request.error)

	def test_run_prices_equal_engine_request_prices(self):
		request = self.run_ca147()
		groups = group_by_assembly(FIXTURES / name for name in CA147_FILES).values()
		analyses = {analysis.drawing.drawing_number: analysis for analysis in map(analyze_assembly, groups)}
		for quantity in QUANTITIES:
			expected = price_analyses(analyses, RateCard(), quantity)
			for row in request.assemblies:
				prices = json.loads(row.tier_prices)[str(quantity)]
				self.assertAlmostEqual(
					prices["unit_price"], expected[row.drawing_number].unit_price, places=6
				)
				self.assertEqual(prices["quoted_unit_price"], expected[row.drawing_number].quoted_unit_price)

	def test_corrupt_file_fails_loudly(self):
		request = self.make_request(["CA147-180-031-000B.PDF"])
		self.attach(request, "CA147-180-031-000B.STEP", os.urandom(4096))
		request.save()
		jobs.run_request(request.name)
		request.reload()
		self.assertEqual(request.status, "Failed")
		self.assertIn("CA147-180-031-000B", request.error)
		self.assertEqual((len(request.parts), len(request.assemblies)), (0, 0))

	def test_error_flag_request_fails_without_prices(self):
		request = self.make_request(["CA147-180-031-000B.PDF"])
		jobs.run_request(request.name)
		request.reload()
		self.assertEqual(request.status, "Failed")
		self.assertIn("MISSING_STEP", request.error)
		self.assertIn("MISSING_STEP", [row.code for row in request.review_flags])
		self.assertEqual(len(request.assemblies), 1)
		self.assertFalse(request.assemblies[0].tier_prices)
		self.assertFalse(request.assemblies[0].quoted_unit_price)

	def test_unexpected_error_marks_failed_and_reraises(self):
		request = self.make_request(["CA147-180-031-000B.PDF"])
		with (
			patch("cad_quote.quote_request.analysis.analyze_assembly", side_effect=RuntimeError("boom")),
			patch.object(frappe, "log_error") as log_error,
			self.assertRaises(RuntimeError),
		):
			jobs.run_request(request.name)
		request.reload()
		self.assertEqual(request.status, "Failed")
		self.assertIn("boom", request.error)
		log_error.assert_called_once()

	def test_rerun_preserves_overrides_and_is_idempotent(self):
		request = self.run_ca147()
		counts = (len(request.assemblies), len(request.parts), len(request.review_flags))
		request.assemblies[0].weld_override = "300"
		request.parts[0].bends_override = "6"
		request.save()
		jobs.run_request(request.name)
		request.reload()
		self.assertEqual(request.status, "Ready for Review", request.error)
		overrides = [row for row in request.review_flags if row.code == "OVERRIDE_APPLIED"]
		self.assertEqual(len(overrides), 2)
		self.assertEqual((len(request.assemblies), len(request.parts), len(request.review_flags) - 2), counts)
		self.assertEqual(request.assemblies[0].weld_override, "300")
		self.assertEqual(request.assemblies[0].weld_length_mm, 300)
		self.assertEqual(request.assemblies[0].weld_confidence, "manual")
		self.assertEqual(request.parts[0].bends_override, "6")
		self.assertEqual(request.parts[0].bends_confidence, "manual")

	def test_reprice_applies_weld_and_bends_overrides(self):
		request = self.run_ca147()
		assembly = request.assemblies[1]
		before = json.loads(assembly.tier_prices)["1"]["unit_price"]
		index = next(i for i, row in enumerate(request.parts) if row.assembly == assembly.drawing_number)
		card = RateCard()
		assembly.weld_override = str(assembly.weld_estimated_length + 100)
		request.parts[index].bends_override = str(request.parts[index].bends + 2)
		request.save()
		request.reprice()
		request.reload()
		after = json.loads(request.assemblies[1].tier_prices)["1"]["unit_price"]
		markup = (1 + card.packing_pct) * (1 + card.overhead_pct) * (1 + card.profit_pct)
		expected = (100 * card.weld_rate_per_mm + 2 * card.bend_charge) * markup
		self.assertAlmostEqual(after - before, expected, places=6)
		self.assertEqual(request.parts[index].bends_confidence, "manual")
		self.assertEqual(len([row for row in request.review_flags if row.code == "OVERRIDE_APPLIED"]), 2)
		request.parts[index].bends_override = ""
		request.save()
		request.reprice()
		request.reload()
		self.assertEqual(request.parts[index].bends_confidence, "measured")

	def test_reprice_refuses_failed_request(self):
		request = self.make_request(["CA147-180-031-000B.PDF"])
		jobs.run_request(request.name)
		request.reload()
		with self.assertRaises(frappe.ValidationError):
			request.reprice()

	def test_invalid_override_is_refused(self):
		request = self.run_ca147()
		request.parts[0].bends_override = "1.5"
		with self.assertRaises(frappe.ValidationError):
			request.save()
		request.reload()
		request.assemblies[0].weld_override = "-1"
		with self.assertRaises(frappe.ValidationError):
			request.save()

	def run_ca147(self):
		request = self.make_request(CA147_FILES)
		jobs.run_request(request.name)
		request.reload()
		return request

	def make_request(self, file_names):
		request = frappe.get_doc({"doctype": "CAD Quote Request", "customer": self.customer}).insert()
		self.request_names.append(request.name)
		for file_name in file_names:
			self.attach(request, file_name, (FIXTURES / file_name).read_bytes())
		request.save()
		return request

	def attach(self, request, file_name, content):
		file_doc = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"CQ-TEST-{self.token}-{file_name}",
				"content": content,
				"is_private": 1,
				"attached_to_doctype": "CAD Quote Request",
				"attached_to_name": request.name,
			}
		).insert()
		self.created_files.append((file_doc.name, file_doc.file_url, file_doc.get_full_path()))
		request.append("files", {"file": file_doc.file_url})

	def remove_records(self):
		for name in self.request_names:
			frappe.delete_doc("CAD Quote Request", name, force=True, ignore_missing=True)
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
