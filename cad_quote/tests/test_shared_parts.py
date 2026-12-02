import json

import frappe

from cad_quote import jobs
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.request_case import RequestTestCase

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
SHARED_PART = "CA147-180-030-005"
TWIN_PART = "CA147-180-040-009"


class TestSharedParts(RequestTestCase):
	"""The same part number in two assemblies: its twin 040-009 is renamed to 030-005."""

	def make_shared_request(self):
		request = self.run_ca147()
		twin = next(row for row in request.parts if row.part_number == TWIN_PART)
		frappe.db.set_value("CAD Quote Part", twin.name, "part_number", SHARED_PART)
		request.reload()
		return request

	def get_shared_rows(self, request) -> list:
		return [row for row in request.parts if row.part_number == SHARED_PART]

	def test_override_on_one_row_applies_to_every_row_and_survives(self):
		request = self.make_shared_request()
		self.get_shared_rows(request)[0].bends_override = "3"
		request.save()
		self.assertEqual([row.bends_override for row in self.get_shared_rows(request)], ["3", "3"])
		self.get_shared_rows(request)[1].bends_override = ""
		request.save()
		self.assertEqual([row.bends_override for row in self.get_shared_rows(request)], ["3", "3"])
		self.assertEqual(json.loads(request.overrides)["parts"][SHARED_PART]["bends"], "3")
		jobs.run_request(request.name)
		request.reload()
		self.assertEqual([row.bends_override for row in self.get_shared_rows(request)], ["3"])
		for row in self.get_shared_rows(request):
			row.bends_override = ""
		request.save()
		self.assertNotIn(SHARED_PART, json.loads(request.overrides)["parts"])

	def test_conflicting_overrides_are_refused(self):
		request = self.make_shared_request()
		first, second = self.get_shared_rows(request)
		first.bends_override, second.bends_override = "3", "4"
		with self.assertRaisesRegex(frappe.ValidationError, f"rows {first.idx} and {second.idx}"):
			request.save()

	def test_part_cost_is_kept_per_assembly(self):
		request = self.make_shared_request()
		request.reprice()
		costs = {row.assembly: row.part_cost for row in self.get_shared_rows(request)}
		card_setup = json.loads(request.rate_card_snapshot)["setup_charge"]
		first, second = (row.assembly for row in self.get_shared_rows(request))
		self.assertAlmostEqual(costs[first] - costs[second], card_setup, places=6)
