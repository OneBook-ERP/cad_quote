import json
import re
from pathlib import Path
from unittest.mock import call, patch

import frappe
from frappe.tests import UnitTestCase

from cad_quote import jobs
from cad_quote.cad_quote.doctype.cad_quote_request.cad_quote_request import CADQuoteRequest
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.request_case import DOCTYPE, RequestTestCase

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
FORM_SCRIPT = Path(frappe.get_app_path("cad_quote", "cad_quote", "doctype", "cad_quote_request")) / (
	"cad_quote_request.js"
)
REJECTION_CHUTE = ("CA147-180-031-000B.PDF", "CA147-180-031-000B.STEP")
FORM_METHODS = {"generate", "reprice", "create_quotation", "clear_stored_override"}


class TestFormScript(UnitTestCase):
	def test_every_server_method_in_the_form_script_is_whitelisted(self):
		source = FORM_SCRIPT.read_text()
		methods = set(re.findall(r"call_request_method\(\s*frm,\s*\"(\w+)\"", source))
		self.assertEqual(methods, FORM_METHODS)
		for name in methods:
			method = getattr(CADQuoteRequest, name)
			self.assertIn(method, frappe.whitelisted, name)
			self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[method], ["POST"], name)

	def test_form_script_listens_for_the_job_event(self):
		self.assertIn(f'"{jobs.UPDATE_EVENT}"', FORM_SCRIPT.read_text())


class TestRequestRealtime(RequestTestCase):
	def assert_published(self, publish, request_name: str, status: str):
		self.assertEqual(
			publish.call_args_list[-1],
			call(
				jobs.UPDATE_EVENT,
				{"name": request_name, "status": status},
				doctype=DOCTYPE,
				docname=request_name,
				after_commit=True,
			),
		)

	def test_ready_for_review_is_published(self):
		with patch.object(frappe, "publish_realtime") as publish:
			request = self.run_ca147(REJECTION_CHUTE)
		self.assertEqual(request.status, "Ready for Review", request.error)
		self.assert_published(publish, request.name, "Ready for Review")

	def test_failed_is_published(self):
		with patch.object(frappe, "publish_realtime") as publish:
			request = self.run_ca147(REJECTION_CHUTE[:1])
		self.assertEqual(request.status, "Failed")
		self.assert_published(publish, request.name, "Failed")

	def test_unexpected_failure_is_published(self):
		request = self.make_request(REJECTION_CHUTE[:1])
		with (
			patch.object(frappe, "publish_realtime") as publish,
			patch("cad_quote.quote_request.analysis.analyze_assembly", side_effect=RuntimeError("boom")),
			self.assertRaises(RuntimeError),
		):
			jobs.run_request(request.name)
		self.assert_published(publish, request.name, "Failed")


class TestRequestHardening(RequestTestCase):
	def test_failed_savepoint_rollback_still_ends_failed_and_commits(self):
		request = self.make_request(REJECTION_CHUTE[:1])
		committed = []

		def rollback(save_point=None):
			if save_point:
				raise RuntimeError("savepoint does not exist")

		def commit():
			committed.append(frappe.db.get_value(DOCTYPE, request.name, ["status", "error"]))

		with (
			patch.object(frappe.db, "rollback", side_effect=rollback) as full_rollback,
			patch("cad_quote.jobs.commit_outside_tests", side_effect=commit),
			patch("cad_quote.quote_request.analysis.analyze_assembly", side_effect=RuntimeError("boom")),
			self.assertRaises(RuntimeError),
		):
			jobs.run_request(request.name)
		full_rollback.assert_called_with()
		status, error = committed[-1]
		self.assertEqual(status, "Failed")
		self.assertIn("boom", error)

	def test_reprice_with_error_flags_names_them(self):
		request = self.run_ca147(REJECTION_CHUTE)
		request.append("review_flags", {"code": "CQ_TEST", "severity": "error", "message": "test"})
		request.save()
		request.db_set("status", "Failed")
		with self.assertRaisesRegex(frappe.ValidationError, "CQ_TEST"):
			request.reprice()
		self.assertEqual(frappe.db.get_value(DOCTYPE, request.name, "status"), "Failed")

	def test_override_of_another_revision_can_be_cleared(self):
		request = self.run_ca147(REJECTION_CHUTE)
		part_number = request.parts[0].part_number
		request.parts[0].bends_override = "6"
		request.save()
		store = json.loads(request.overrides)
		store["parts"][part_number]["revision"] = "Z"
		request.db_set("overrides", json.dumps(store))
		jobs.run_request(request.name)
		request.reload()
		with self.assertRaises(frappe.ValidationError):
			request.clear_stored_override(part_number, "Y")
		request.reload()
		request.clear_stored_override(part_number, "Z")
		request.reload()
		self.assertNotIn(part_number, json.loads(request.overrides)["parts"])
		self.assertNotIn("OVERRIDE_REVISION_CHANGED", [row.code for row in request.review_flags])
		self.assertEqual(request.status, "Ready for Review", request.error)
