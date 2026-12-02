import json
import os
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, now_datetime

from cad_quote import jobs
from cad_quote.cad_quote.doctype.cad_quote_settings.cad_quote_settings import get_rate_card
from cad_quote.engine.step_reader import StepReadError
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.request_case import DOCTYPE, FIXTURES, RequestTestCase, get_markup

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
CONTROLLER = "cad_quote.cad_quote.doctype.cad_quote_request.cad_quote_request"
REJECTION_CHUTE = ("CA147-180-031-000B.PDF", "CA147-180-031-000B.STEP")


def get_first_price(request, index: int) -> float:
	return json.loads(request.assemblies[index].tier_prices)[request.quantities.split(",")[0].strip()][
		"unit_price"
	]


class TestRequestFiles(RequestTestCase):
	def test_renamed_uploads_still_pair(self):
		request = self.make_request([])
		for name in REJECTION_CHUTE:
			self.attach(request, name, get_other_content(name), add_row=False)
			renamed = self.attach(request, name, get_unique_content(name))
			self.assertTrue(
				Path(renamed.file_name).stem.endswith(renamed.content_hash[-6:]), renamed.file_name
			)
		request.save()
		self.assertEqual({row.assembly_key for row in request.files}, {f"{self.prefix}CA147-180-031-000B"})
		jobs.run_request(request.name)
		request.reload()
		self.assertEqual(request.status, "Ready for Review", request.error)
		self.assertEqual((len(request.assemblies), len(request.parts)), (1, 3))

	def test_repeated_key_and_extension_is_refused(self):
		request = self.make_request(["CA147-180-031-000B.PDF", "CA147-180-041-000B.PDF"])
		request.files[1].assembly_key = request.files[0].assembly_key
		with self.assertRaises(frappe.ValidationError) as context:
			request.save()
		self.assertIn("rows 1 and 2", str(context.exception))

	def test_same_key_with_other_extension_case_is_refused(self):
		request = self.make_request(["CA147-180-031-000B.PDF"])
		lower = self.attach(request, "CA147-180-031-000B.pdf", get_other_content("x.PDF"))
		self.assertTrue(lower.file_url.endswith(".pdf"), lower.file_url)
		request.files[1].assembly_key = request.files[0].assembly_key
		with self.assertRaisesRegex(frappe.ValidationError, "rows 1 and 2"):
			request.save()

	def test_unsafe_assembly_keys_are_refused(self):
		request = self.make_request(["CA147-180-031-000B.PDF"])
		for key in ("../CA147", "CA147/031", "CA147\\031", "..", " CA147", "CA147 "):
			request.reload()
			request.files[0].assembly_key = key
			with self.assertRaisesRegex(frappe.ValidationError, "File row 1: assembly key"):
				request.save()

	def test_file_of_another_document_is_refused(self):
		request = self.make_request([])
		other = self.make_request([])
		file_doc = self.attach(other, "CA147-180-031-000B.PDF", (FIXTURES / REJECTION_CHUTE[0]).read_bytes())
		request.append("files", {"file": file_doc.file_url})
		with self.assertRaises(frappe.ValidationError):
			request.save()


class TestRequestJobState(RequestTestCase):
	def make_stuck_request(self, minutes_ago: int):
		request = self.make_request(["CA147-180-031-000B.PDF"])
		modified = add_to_date(now_datetime(), minutes=-minutes_ago)
		frappe.db.set_value(
			DOCTYPE, request.name, {"status": "Processing", "modified": modified}, update_modified=False
		)
		request.reload()
		return request

	def test_stale_job_is_queued_again(self):
		request = self.make_stuck_request(minutes_ago=30)
		with (
			patch(f"{CONTROLLER}.is_job_enqueued", return_value=False),
			patch.object(frappe, "enqueue") as enqueue,
		):
			request.generate()
		enqueue.assert_called_once()
		self.assertEqual(frappe.db.get_value(DOCTYPE, request.name, "status"), "Queued")

	def test_live_job_is_not_queued_again(self):
		request = self.make_stuck_request(minutes_ago=30)
		with (
			patch(f"{CONTROLLER}.is_job_enqueued", return_value=True),
			patch.object(frappe, "enqueue") as enqueue,
		):
			request.generate()
		enqueue.assert_not_called()

	def test_reprice_refused_while_processing(self):
		request = self.make_stuck_request(minutes_ago=0)
		with self.assertRaises(frappe.ValidationError):
			request.reprice()


class TestRequestOverrides(RequestTestCase):
	def test_override_survives_failed_rerun(self):
		request = self.run_ca147()
		part_number = request.parts[0].part_number
		request.parts[0].bends_override = "6"
		request.save()
		with patch("cad_quote.quote_request.analysis.analyze_assembly", side_effect=StepReadError("bad")):
			jobs.run_request(request.name)
		request.reload()
		self.assertEqual((request.status, len(request.parts)), ("Failed", 0))
		self.assertEqual(json.loads(request.overrides)["parts"][part_number]["bends"], "6")
		jobs.run_request(request.name)
		request.reload()
		self.assertEqual(request.status, "Ready for Review", request.error)
		row = next(row for row in request.parts if row.part_number == part_number)
		self.assertEqual((row.bends_override, row.bends_confidence), ("6", "manual"))

	def test_override_for_another_revision_is_kept_but_not_applied(self):
		request = self.run_ca147()
		part_number = request.parts[0].part_number
		request.parts[0].bends_override = "6"
		request.save()
		store = json.loads(request.overrides)
		store["parts"][part_number]["revision"] = "Z"
		request.db_set("overrides", json.dumps(store))
		jobs.run_request(request.name)
		request.reload()
		row = next(row for row in request.parts if row.part_number == part_number)
		self.assertFalse(row.bends_override)
		flags = [flag for flag in request.review_flags if flag.code == "OVERRIDE_REVISION_CHANGED"]
		self.assertEqual([flag.part_number for flag in flags], [part_number])
		self.assertEqual(json.loads(request.overrides)["parts"][part_number]["revision"], "Z")

	def test_weld_override_for_another_revision_is_kept_but_not_applied(self):
		request, drawing_number = self.run_with_weld_override("500")
		self.set_stored_weld(request, drawing_number, {"revision": "Z", "value": "500"})
		jobs.run_request(request.name)
		request.reload()
		row = next(row for row in request.assemblies if row.drawing_number == drawing_number)
		self.assertFalse(row.weld_override)
		self.assertEqual(row.weld_length_mm, row.weld_estimated_length)
		codes = [
			(flag.code, flag.part_number) for flag in request.review_flags if flag.assembly == drawing_number
		]
		self.assertIn(("OVERRIDE_REVISION_CHANGED", None), codes)
		self.assertIn(("WELD_ESTIMATED", None), codes)
		self.assertEqual(json.loads(request.overrides)["welds"][drawing_number]["revision"], "Z")
		request.clear_stored_override(drawing_number, "Z")
		request.reload()
		self.assertNotIn(drawing_number, json.loads(request.overrides)["welds"])
		self.assertNotIn("OVERRIDE_REVISION_CHANGED", [flag.code for flag in request.review_flags])

	def test_legacy_weld_override_belongs_to_the_current_revision(self):
		request, drawing_number = self.run_with_weld_override("500")
		self.set_stored_weld(request, drawing_number, "500")
		jobs.run_request(request.name)
		request.reload()
		row = next(row for row in request.assemblies if row.drawing_number == drawing_number)
		self.assertEqual((row.weld_override, row.weld_length_mm), ("500", 500))
		stored = json.loads(request.overrides)["welds"][drawing_number]
		self.assertEqual(stored, {"revision": row.revision, "value": "500"})

	def run_with_weld_override(self, value: str):
		request = self.run_ca147()
		request.assemblies[1].weld_override = value
		request.save()
		return request, request.assemblies[1].drawing_number

	def set_stored_weld(self, request, drawing_number: str, stored):
		store = json.loads(request.overrides)
		store["welds"][drawing_number] = stored
		request.db_set("overrides", json.dumps(store))

	def test_saving_an_override_reprices(self):
		request = self.run_ca147()
		card = get_rate_card()
		before = get_first_price(request, 1)
		estimate = request.assemblies[1].weld_estimated_length
		request.assemblies[1].weld_override = str(estimate + 100)
		request.save()
		request.reload()
		self.assertEqual(request.assemblies[1].weld_length_mm, estimate + 100)
		expected = 100 * card.weld_rate_per_mm * get_markup(card)
		self.assertAlmostEqual(get_first_price(request, 1) - before, expected, places=6)
		request.assemblies[1].weld_override = ""
		request.save()
		request.reload()
		self.assertEqual(request.assemblies[1].weld_length_mm, estimate)
		self.assertAlmostEqual(get_first_price(request, 1), before, places=6)

	def test_override_that_cannot_be_priced_is_not_saved(self):
		request = self.run_ca147()
		before = get_first_price(request, 0)
		request.parts[0].blank_length_override = "1"
		with self.assertRaises(frappe.ValidationError):
			request.save()
		request.reload()
		self.assertFalse(request.parts[0].blank_length_override)
		self.assertEqual(get_first_price(request, 0), before)


def get_other_content(file_name: str) -> bytes:
	"""Different bytes of the same kind, so the upload takes the name first; Frappe checks PDFs."""
	if file_name.endswith(".PDF"):
		return get_unique_content("CA147-180-041-000B.PDF")
	return os.urandom(2048)


def get_unique_content(file_name: str) -> bytes:
	"""A fixture with a unique comment, so Frappe cannot reuse a site File of the same content."""
	content = (FIXTURES / file_name).read_bytes()
	comment = frappe.generate_hash(length=12).encode()
	if file_name.endswith(".PDF"):
		return content + b"%" + comment + b"\r\n"
	first_line, rest = content.split(b"\n", 1)
	return first_line + b"\n/* " + comment + b" */\n" + rest
