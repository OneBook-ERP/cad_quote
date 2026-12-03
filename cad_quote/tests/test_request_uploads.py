import json
from pathlib import Path

import frappe
from frappe.desk.form.meta import get_meta
from frappe.tests import UnitTestCase

from cad_quote import jobs
from cad_quote.builders.build import validate_buildable
from cad_quote.quote_request.files import FILE_KINDS, has_files_changed
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES
from cad_quote.tests.request_case import CA147_FILES, DOCTYPE, FIXTURES, RequestTestCase

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
DOCTYPE_FOLDER = Path(frappe.get_app_path("cad_quote", "cad_quote", "doctype", "cad_quote_request"))
UPLOAD_SCRIPT = DOCTYPE_FOLDER / "cad_quote_request_upload.js"
REJECTION_CHUTE_PDF = "CA147-180-031-000B.PDF"
REJECTION_CHUTE = (REJECTION_CHUTE_PDF, "CA147-180-031-000B.STEP")
FILES_CHANGED = "Files changed since the last Generate"


def get_temporary_name() -> str:
	"""Name the desk gives an unsaved request, as in frappe.model.get_new_name."""
	return f"new-cad-quote-request-{frappe.generate_hash(length=10)}"


class TestUploadedFiles(RequestTestCase):
	def attach_fixture(self, request, file_name: str, stored_name: str | None = None, add_row=True):
		content = (FIXTURES / file_name).read_bytes()
		return self.attach(request, stored_name or file_name, content, add_row=add_row)

	def insert_unsaved(self, temporary_name: str, file_url: str):
		"""Insert the way desk savedocs does for a new form: rows first, temporary name recorded."""
		request = frappe.get_doc({"doctype": DOCTYPE, "customer": self.customer, "files": [{"file": file_url}]})
		request.set("__temporary_name", temporary_name)
		request.insert()
		self.request_names.append(request.name)
		return request

	def test_file_uploaded_before_the_first_save_is_found(self):
		temporary_name = get_temporary_name()
		unsaved = frappe._dict(name=temporary_name)
		file_doc = self.attach_fixture(unsaved, REJECTION_CHUTE_PDF, add_row=False)
		request = self.insert_unsaved(temporary_name, file_doc.file_url)
		self.assertEqual(request.files[0].kind, "PDF")
		self.assertEqual(request.files[0].assembly_key, f"{self.prefix}CA147-180-031-000B")
		self.assertEqual(frappe.db.get_value("File", file_doc.name, "attached_to_name"), request.name)

	def test_file_of_another_unsaved_request_is_refused(self):
		unsaved = frappe._dict(name=get_temporary_name())
		file_doc = self.attach_fixture(unsaved, REJECTION_CHUTE_PDF, add_row=False)
		with self.assertRaisesRegex(frappe.ValidationError, "no file attached to this request"):
			self.insert_unsaved(get_temporary_name(), file_doc.file_url)

	def test_temporary_name_must_be_the_desk_format(self):
		other = self.make_request([REJECTION_CHUTE_PDF])
		file_doc = frappe.get_doc("File", {"file_url": other.files[0].file, "attached_to_name": other.name})
		with self.assertRaisesRegex(frappe.ValidationError, "no file attached to this request"):
			self.insert_unsaved(other.name, file_doc.file_url)
		self.assertEqual(frappe.db.get_value("File", file_doc.name, "attached_to_name"), other.name)

	def test_temporary_file_of_another_user_is_refused(self):
		temporary_name = get_temporary_name()
		file_doc = self.attach_fixture(frappe._dict(name=temporary_name), REJECTION_CHUTE_PDF, add_row=False)
		file_doc.db_set("owner", "Guest")
		with self.assertRaisesRegex(frappe.ValidationError, "no file attached to this request"):
			self.insert_unsaved(temporary_name, file_doc.file_url)
		self.assertEqual(frappe.db.get_value("File", file_doc.name, "attached_to_name"), temporary_name)

	def test_saving_again_after_the_temporary_name_flow(self):
		temporary_name = get_temporary_name()
		file_doc = self.attach_fixture(frappe._dict(name=temporary_name), REJECTION_CHUTE_PDF, add_row=False)
		request = self.insert_unsaved(temporary_name, file_doc.file_url)
		request.reload()
		request.quantities = "1,10"
		request.save()
		self.assertEqual(request.files[0].kind, "PDF")

	def test_many_uploads_are_sorted_by_assembly_then_kind(self):
		request = self.make_request([])
		for file_name in reversed(CA147_FILES):
			self.attach_fixture(request, file_name)
		request.save()
		request.reload()
		expected = [
			(f"{self.prefix}CA147-180-{number}-000B", kind)
			for number in ("031", "041")
			for kind in ("PDF", "STEP", "DXF")
		]
		self.assertEqual([(row.assembly_key, row.kind) for row in request.files], expected)
		self.assertEqual([row.idx for row in request.files], [1, 2, 3, 4, 5, 6])

	def test_same_upload_twice_is_refused_readably(self):
		request = self.make_request([REJECTION_CHUTE_PDF])
		again = self.attach_fixture(request, REJECTION_CHUTE_PDF, add_row=False)
		self.assertEqual(again.file_url, request.files[0].file)
		request.append("files", {"file": again.file_url})
		with self.assertRaisesRegex(frappe.ValidationError, "rows 1 and 2 are both PDF files"):
			request.save()

	def test_uppercase_and_mixed_case_extensions_are_read(self):
		request = self.make_request([])
		self.attach_fixture(request, "CA147-180-031-000B.STEP", "CA147-180-031-000B.STP")
		self.attach_fixture(request, "CA147-180-031-000B.DXF", "CA147-180-031-000B.Dxf")
		request.save()
		self.assertEqual([row.kind for row in request.files], ["STEP", "DXF"])

	def test_unsupported_extension_is_refused_readably(self):
		request = self.make_request([])
		self.attach(request, "notes.txt", b"not a drawing")
		with self.assertRaisesRegex(
			frappe.ValidationError, r"File row 1: CQ-TEST-\w+-notes.txt is not a PDF, STEP or DXF file"
		):
			request.save()


	def test_saved_row_of_another_type_still_saves(self):
		request = self.make_request([REJECTION_CHUTE_PDF])
		legacy = self.attach(request, "notes.txt", b"not a drawing", add_row=False)
		row = request.append("files", {"file": legacy.file_url, "kind": "Other", "assembly_key": "notes"})
		row.db_insert()
		request.reload()
		request.quantities = "1,10"
		request.save()
		self.assertEqual([row.kind for row in request.files], ["PDF", "Other"])


class TestFilesChanged(RequestTestCase):
	def test_changed_files_refuse_reprice_and_quotation_until_generate(self):
		request = self.run_ca147(REJECTION_CHUTE)
		self.assertEqual(request.status, "Ready for Review", request.error)
		self.assertFalse(has_files_changed(request))
		dxf = "CA147-180-031-000B.DXF"
		self.attach(request, dxf, (FIXTURES / dxf).read_bytes())
		request.save()
		self.assertTrue(has_files_changed(request))
		request.run_method("onload")
		self.assertTrue(request.get_onload("files_changed"))
		with self.assertRaisesRegex(frappe.ValidationError, FILES_CHANGED):
			request.reprice()
		with self.assertRaisesRegex(frappe.ValidationError, FILES_CHANGED):
			validate_buildable(request)
		jobs.run_request(request.name)
		request.reload()
		self.assertFalse(has_files_changed(request))

	def test_removed_file_counts_as_changed(self):
		request = self.run_ca147(REJECTION_CHUTE)
		request.files = request.files[:1]
		request.save()
		self.assertTrue(has_files_changed(request))

	def test_request_generated_before_digests_counts_as_current(self):
		request = self.run_ca147(REJECTION_CHUTE)
		for row in request.files:
			row.db_set("files_digest", None)
		request.reload()
		self.assertFalse(has_files_changed(request))
		request.reprice()


class TestUploadScript(UnitTestCase):
	def test_upload_script_is_loaded_with_the_form(self):
		form_code = get_meta(DOCTYPE, cached=False).get("__js")
		self.assertIn("cad_quote_request_upload.js", form_code)
		self.assertIn(UPLOAD_SCRIPT.read_text(), form_code)

	def test_upload_area_sits_above_the_files_table(self):
		meta = json.loads((DOCTYPE_FOLDER / "cad_quote_request.json").read_text())
		order = meta["field_order"]
		self.assertEqual(order.index("upload_area") + 1, order.index("files"))
		field = next(field for field in meta["fields"] if field["fieldname"] == "upload_area")
		self.assertEqual(field["fieldtype"], "HTML")

	def test_upload_script_accepts_the_kinds_the_server_reads(self):
		source = UPLOAD_SCRIPT.read_text()
		for extension in FILE_KINDS:
			self.assertIn(f'"{extension}"', source)
