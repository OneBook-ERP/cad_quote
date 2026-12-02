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
from cad_quote.tests.request_case import CA147_FILES, DOCTYPE, FIXTURES, RequestTestCase

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
PUBLIC_JS = Path(frappe.get_app_path("cad_quote", "public", "js"))
PREVIEW_SCRIPT = (
	Path(frappe.get_app_path("cad_quote", "cad_quote", "doctype", "cad_quote_request"))
	/ "cad_quote_request_preview.js"
)
SVG_PREFIX = "data:image/svg+xml;base64,"
PNG_PREFIX = "data:image/png;base64,"
REJECTION_CHUTE = "CA147-180-031-000B"


class TestPreviewEndpoints(RequestTestCase):
	def setUp(self):
		super().setUp()
		self.request = self.make_request(CA147_FILES)
		self.addCleanup(frappe.set_user, frappe.session.user)

	def get_row(self, number: str, kind: str):
		key = f"{self.prefix}CA147-180-{number}-000B"
		return next(row for row in self.request.files if row.assembly_key == key and row.kind == kind)

	def get_preview(self, number: str, kind: str, page: int = 0) -> dict:
		return preview.get_preview(self.request.name, self.get_row(number, kind).file, kind, page)

	def test_manifest_lists_each_assembly_with_files_pages_and_matched_bom(self):
		manifest = preview.get_preview_manifest(self.request.name)
		assemblies = {row["key"]: row for row in manifest["assemblies"]}
		self.assertEqual(sorted(assemblies), [f"{self.prefix}CA147-180-{n}-000B" for n in ("031", "041")])
		rejection = assemblies[f"{self.prefix}{REJECTION_CHUTE}"]
		self.assertEqual(set(rejection["files"]), {"PDF", "STEP", "DXF"})
		self.assertEqual(rejection["files"]["STEP"]["file_url"], self.get_row("031", "STEP").file)
		self.assertEqual(rejection["pages"], 4)
		self.assertIsNone(rejection["error"])
		self.assertEqual(rejection["bom"]["drawing_number"], "CA147-180-031-000")
		self.assertEqual(sorted(row["solid_index"] for row in rejection["bom"]["rows"]), [0, 1, 2])
		self.assertEqual(assemblies[f"{self.prefix}CA147-180-041-000B"]["pages"], 5)

	def test_manifest_includes_the_assembly_review_flags(self):
		self.request.append(
			"review_flags",
			{"code": "CQ_TEST", "severity": "warn", "message": "test", "assembly": "CA147-180-031-000"},
		)
		self.request.save()
		manifest = preview.get_preview_manifest(self.request.name)
		flags = {row["key"]: row["flags"] for row in manifest["assemblies"]}
		self.assertEqual([flag["code"] for flag in flags[f"{self.prefix}{REJECTION_CHUTE}"]], ["CQ_TEST"])
		self.assertEqual(flags[f"{self.prefix}CA147-180-041-000B"], [])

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

	def test_step_preview_is_a_mesh_per_solid(self):
		mesh = self.get_preview("041", "STEP")["mesh"]
		self.assertEqual([solid["index"] for solid in mesh["solids"]], [0, 1, 2, 3])

	def test_preview_is_private_to_the_browser(self):
		self.get_preview("031", "DXF")
		self.assertTrue(frappe.local.response_headers["Cache-Control"].startswith("private"))

	def test_second_preview_of_the_same_content_is_served_from_cache(self):
		file_doc = frappe.get_doc("File", {"file_url": self.get_row("031", "DXF").file})
		frappe.cache.delete_value(preview.get_cache_key("DXF", file_doc.content_hash, 0))
		with patch.object(preview, "dxf_to_svg", wraps=dxf_svg.dxf_to_svg) as render:
			first = self.get_preview("031", "DXF")
			second = self.get_preview("031", "DXF")
		self.assertEqual(render.call_count, 1)
		self.assertEqual(first, second)

	def test_user_without_read_permission_is_refused(self):
		file_url = self.get_row("031", "DXF").file
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			preview.get_preview_manifest(self.request.name)
		with self.assertRaises(frappe.PermissionError):
			preview.get_preview(self.request.name, file_url, "DXF")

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

	def test_unreadable_file_returns_a_readable_error(self):
		request = self.make_request([])
		self.attach(request, "BROKEN.DXF", b"0\nSECTION\n2\nNOPE\n")
		request.save()
		result = preview.get_preview(request.name, request.files[0].file, "DXF")
		self.assertIn("cannot read DXF", result["error"])
		self.assertNotIn("data_uri", result)


class TestPreviewForm(RequestTestCase):
	def test_endpoints_are_whitelisted_for_get(self):
		for method in (preview.get_preview_manifest, preview.get_preview):
			self.assertIn(method, frappe.whitelisted)
			self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[method], ["GET"])

	def test_viewer_calls_only_the_preview_endpoints(self):
		source = "\n".join(path.read_text() for path in PUBLIC_JS.rglob("*.js"))
		called = set(re.findall(r"cad_quote\.quote_request\.preview\.(\w+)", source))
		self.assertEqual(called, {"get_preview_manifest", "get_preview"})

	def test_preview_tab_holds_the_viewer_field_and_script_loads_the_bundle(self):
		meta = frappe.get_meta(DOCTYPE)
		self.assertEqual(meta.get_field("preview_tab").fieldtype, "Tab Break")
		self.assertEqual(meta.get_field("preview_view").fieldtype, "HTML")
		self.assertIn("cad_quote_viewer.bundle.js", PREVIEW_SCRIPT.read_text())
		self.assertIn("cad_quote.preview", get_meta(DOCTYPE, cached=False).get("__js"))
		self.assertTrue((PUBLIC_JS / "cad_quote_viewer.bundle.js").is_file())
