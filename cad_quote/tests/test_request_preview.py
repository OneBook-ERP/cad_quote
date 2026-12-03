import base64
import re
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.desk.form.meta import get_meta

from cad_quote.engine.preview import dxf_svg
from cad_quote.quote_request import preview
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.preview_case import PreviewCase
from cad_quote.tests.request_case import DOCTYPE, FIXTURES, RequestTestCase

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
PUBLIC_JS = Path(frappe.get_app_path("cad_quote", "public", "js"))
PREVIEW_SCRIPT = (
	Path(frappe.get_app_path("cad_quote", "cad_quote", "doctype", "cad_quote_request"))
	/ "cad_quote_request_preview.js"
)
SVG_PREFIX = "data:image/svg+xml;base64,"
PNG_PREFIX = "data:image/png;base64,"
REJECTION_CHUTE = "CA147-180-031-000B"
NO_ROLE_USER = "cq-test-preview-no-role@example.com"


class TestPreviewManifest(PreviewCase):
	def test_manifest_lists_files_without_parsing_until_the_summary_is_built(self):
		with patch.object(preview, "get_drawing_summary") as summary:
			manifest = preview.get_preview_manifest(self.request.name)
		summary.assert_not_called()
		assemblies = {row["key"]: row for row in manifest["assemblies"]}
		self.assertEqual(sorted(assemblies), [self.get_key("031"), self.get_key("041")])
		rejection = assemblies[self.get_key("031")]
		self.assertEqual(set(rejection["files"]), {"PDF", "STEP", "DXF"})
		self.assertEqual(rejection["files"]["STEP"]["file_url"], self.get_row("031", "STEP").file)
		self.assertIsNone(rejection["summary"])

	def test_assembly_summary_has_pages_and_matched_bom_and_is_then_in_the_manifest(self):
		summary = preview.get_assembly_summary(self.request.name, self.get_key("031"))
		self.assertEqual(summary["pages"], 4)
		self.assertIsNone(summary["error"])
		self.assertEqual(summary["bom"]["drawing_number"], "CA147-180-031-000")
		self.assertEqual(sorted(row["solid_index"] for row in summary["bom"]["rows"]), [0, 1, 2])
		self.assertEqual([len(row["solid_indexes"]) for row in summary["bom"]["rows"]], [1, 1, 1])
		manifest = preview.get_preview_manifest(self.request.name)
		cached = {row["key"]: row["summary"] for row in manifest["assemblies"]}
		self.assertEqual(cached[self.get_key("031")], summary)
		self.assertIsNone(cached[self.get_key("041")])

	def test_summary_includes_the_assembly_review_flags(self):
		flag = {"code": "CQ_TEST", "severity": "warn", "message": "test", "assembly": "CA147-180-031-000"}
		self.request.append("review_flags", flag)
		self.request.save()
		rejection = preview.get_assembly_summary(self.request.name, self.get_key("031"))
		self.assertEqual([flag["code"] for flag in rejection["flags"]], ["CQ_TEST"])
		self.assertEqual(preview.get_assembly_summary(self.request.name, self.get_key("041"))["flags"], [])

	def test_unknown_assembly_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "is not an assembly of this request"):
			preview.get_assembly_summary(self.request.name, "CA147-NOPE")


class TestPreviewEndpoints(PreviewCase):
	def test_dxf_preview_is_an_svg_data_uri(self):
		result = self.get_preview("031", "DXF")
		self.assertTrue(result["data_uri"].startswith(SVG_PREFIX))
		svg = base64.b64decode(result["data_uri"][len(SVG_PREFIX) :])
		self.assertEqual(ElementTree.fromstring(svg).get("viewBox"), "0 0 1000000 944444")

	def test_pdf_preview_is_a_png_page(self):
		result = self.get_preview("041", "PDF", page=4)
		self.assertTrue(result["data_uri"].startswith(PNG_PREFIX))
		self.assertEqual(base64.b64decode(result["data_uri"][len(PNG_PREFIX) :])[:4], b"\x89PNG")
		self.assertEqual((result["page"], result["pages"]), (4, 5))

	def test_pdf_page_outside_the_document_is_refused(self):
		for page in (5, -1):
			with self.assertRaisesRegex(frappe.ValidationError, "has no page"):
				self.get_preview("041", "PDF", page=page)

	def test_page_is_ignored_for_dxf_and_step(self):
		with patch.object(preview, "dxf_to_svg", wraps=dxf_svg.dxf_to_svg) as render:
			first = self.get_preview("031", "DXF", page=0)
			second = self.get_preview("031", "DXF", page=7)
		self.assertEqual(render.call_count, 1)
		self.assertEqual(first, second)

	def test_step_preview_is_a_mesh_per_solid(self):
		mesh = self.get_preview("041", "STEP")["mesh"]
		self.assertEqual([solid["index"] for solid in mesh["solids"]], [0, 1, 2, 3])

	def test_preview_is_private_and_revalidated_by_etag(self):
		self.get_preview("031", "DXF")
		headers = frappe.local.response_headers
		self.assertEqual(headers["Cache-Control"], "private, no-cache")
		self.assertTrue(headers["ETag"].startswith('"'))

	def test_guest_is_refused(self):
		file_url = self.get_row("031", "DXF").file
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			preview.get_preview_manifest(self.request.name)
		with self.assertRaises(frappe.PermissionError):
			preview.get_preview(self.request.name, file_url, "DXF")

	def test_logged_in_user_without_read_is_refused(self):
		make_user_without_roles()
		self.addCleanup(frappe.delete_doc, "User", NO_ROLE_USER, force=True, ignore_permissions=True)
		file_url = self.get_row("031", "DXF").file
		frappe.set_user(NO_ROLE_USER)
		for call in (
			lambda: preview.get_preview_manifest(self.request.name),
			lambda: preview.get_assembly_summary(self.request.name, self.get_key("031")),
			lambda: preview.get_preview(self.request.name, file_url, "DXF"),
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_file_not_in_the_files_table_is_refused(self):
		content = (FIXTURES / f"{REJECTION_CHUTE}.DXF").read_bytes()
		other = self.attach(self.request, "OTHER.DXF", content + b"\n", add_row=False)
		with self.assertRaisesRegex(frappe.ValidationError, "not in this request's Files table"):
			preview.get_preview(self.request.name, other.file_url, "DXF")

	def test_kind_must_match_the_file_row(self):
		with self.assertRaisesRegex(frappe.ValidationError, "is a PDF file, not STEP"):
			preview.get_preview(self.request.name, self.get_row("031", "PDF").file, "STEP")

	def test_file_above_the_size_limit_is_not_previewed(self):
		with patch.object(preview, "MAX_PREVIEW_BYTES", 1000):
			result = self.get_preview("031", "DXF")
		self.assertIn("larger than", result["error"])

	def test_remote_or_missing_file_gives_an_error(self):
		remote = frappe._dict(is_remote_file=1, file_name="drawing.pdf")
		self.assertIn("remote file", preview.get_local_path(remote)[1])
		missing = frappe._dict(is_remote_file=0, file_name="drawing.pdf", get_full_path=lambda: "/nonexistent/x.pdf")
		self.assertEqual(preview.get_local_path(missing), (None, "drawing.pdf is missing on the server"))

	def test_unreadable_file_returns_a_readable_error_without_server_paths(self):
		request = self.make_request([])
		self.attach(request, "BROKEN.DXF", b"0\nSECTION\n2\nNOPE\n")
		request.save()
		result = preview.get_preview(request.name, request.files[0].file, "DXF")
		self.assertIn("cannot read DXF", result["error"])
		self.assertNotIn(frappe.get_site_path(), result["error"])
		self.assertNotIn("data_uri", result)


class TestPreviewForm(RequestTestCase):
	def test_endpoints_are_whitelisted_for_get(self):
		for method in (preview.get_preview_manifest, preview.get_assembly_summary, preview.get_preview):
			self.assertIn(method, frappe.whitelisted)
			self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[method], ["GET"])

	def test_viewer_calls_only_the_preview_endpoints(self):
		source = "\n".join(path.read_text() for path in PUBLIC_JS.rglob("*.js"))
		called = set(re.findall(r"cad_quote\.quote_request\.preview\.(\w+)", source))
		self.assertEqual(called, {"get_preview_manifest", "get_assembly_summary", "get_preview"})

	def test_preview_tab_holds_the_viewer_field_and_script_loads_the_bundle(self):
		meta = frappe.get_meta(DOCTYPE)
		self.assertEqual(meta.get_field("preview_tab").fieldtype, "Tab Break")
		self.assertEqual(meta.get_field("preview_view").fieldtype, "HTML")
		self.assertIn("cad_quote_viewer.bundle.js", PREVIEW_SCRIPT.read_text())
		self.assertIn("cad_quote.preview", get_meta(DOCTYPE, cached=False).get("__js"))
		self.assertTrue((PUBLIC_JS / "cad_quote_viewer.bundle.js").is_file())


def make_user_without_roles():
	if frappe.db.exists("User", NO_ROLE_USER):
		return
	frappe.get_doc(
		{"doctype": "User", "email": NO_ROLE_USER, "first_name": "CQ-TEST No Role", "send_welcome_email": 0}
	).insert(ignore_permissions=True)
