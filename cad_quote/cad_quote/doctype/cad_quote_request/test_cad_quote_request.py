import json
import os
from dataclasses import asdict
from unittest.mock import patch

import frappe

from cad_quote import jobs
from cad_quote.cad_quote.doctype.cad_quote_settings.cad_quote_settings import get_rate_card
from cad_quote.engine.pipeline import analyze_assembly, group_by_assembly, price_analyses
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.request_case import (
	CA147_FILES,
	DOCTYPE,
	FIXTURES,
	QUANTITIES,
	RequestTestCase,
	get_markup,
)

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES


class TestCADQuoteRequest(RequestTestCase):
	def test_quantities_default_from_settings(self):
		request = self.make_request([])
		self.assertEqual(request.quantities, frappe.get_single("CAD Quote Settings").default_quantities)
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

	def test_file_kind_and_assembly_key_are_derived(self):
		request = self.make_request(["CA147-180-031-000B.PDF", "CA147-180-031-000B.STEP"])
		self.assertEqual([row.kind for row in request.files], ["PDF", "STEP"])
		self.assertEqual({row.assembly_key for row in request.files}, {f"{self.prefix}CA147-180-031-000B"})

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
		self.assertEqual(frappe.db.get_value(DOCTYPE, request.name, "status"), "Queued")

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
			self.assertEqual(
				sorted(json.loads(row.tier_prices)), sorted(str(quantity) for quantity in QUANTITIES)
			)
			self.assertGreater(row.quoted_unit_price, 0)
			self.assertEqual(row.weld_confidence, "estimated")
		self.assertTrue(all(row.part_cost > 0 for row in request.parts))
		self.assertEqual(json.loads(request.rate_card_snapshot), asdict(get_rate_card()))
		self.assertTrue(request.generated_on)
		self.assertFalse(request.error)

	def test_run_prices_equal_engine_request_prices(self):
		request = self.run_ca147()
		card = get_rate_card()
		groups = group_by_assembly(FIXTURES / name for name in CA147_FILES).values()
		analyses = {
			analysis.drawing.drawing_number: analysis
			for analysis in (analyze_assembly(files, card) for files in groups)
		}
		for quantity in QUANTITIES:
			expected = price_analyses(analyses, card, quantity)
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
			self.assertRaises(RuntimeError),
		):
			jobs.run_request(request.name)
		request.reload()
		self.assertEqual(request.status, "Failed")
		self.assertIn("boom", request.error)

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
		card = get_rate_card()
		assembly.weld_override = str(assembly.weld_estimated_length + 100)
		request.parts[index].bends_override = str(request.parts[index].bends + 2)
		request.save()
		request.reprice()
		request.reload()
		after = json.loads(request.assemblies[1].tier_prices)["1"]["unit_price"]
		expected = (100 * card.weld_rate_per_mm + 2 * card.bend_charge) * get_markup(card)
		self.assertAlmostEqual(after - before, expected, places=6)
		self.assertEqual(request.parts[index].bends_confidence, "manual")
		self.assertEqual(len([row for row in request.review_flags if row.code == "OVERRIDE_APPLIED"]), 2)
		request.parts[index].bends_override = ""
		request.save()
		request.reprice()
		request.reload()
		self.assertEqual(request.parts[index].bends_confidence, "measured")

	def test_reprice_refuses_request_without_parts(self):
		request = self.make_request(["CA147-180-031-000B.PDF"])
		jobs.run_request(request.name)
		request.reload()
		with self.assertRaises(frappe.ValidationError):
			request.reprice()

	def test_reprice_recovers_failed_request_with_parts(self):
		request = self.run_ca147()
		request.db_set({"status": "Failed", "error": "net weight exceeds gross blank"})
		request.reprice()
		request.reload()
		self.assertEqual(request.status, "Ready for Review")
		self.assertFalse(request.error)

	def test_invalid_override_is_refused(self):
		request = self.run_ca147()
		request.parts[0].bends_override = "1.5"
		with self.assertRaises(frappe.ValidationError):
			request.save()
		request.reload()
		request.assemblies[0].weld_override = "-1"
		with self.assertRaises(frappe.ValidationError):
			request.save()
