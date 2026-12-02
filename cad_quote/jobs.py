import time

import frappe
from frappe.utils import now_datetime

from cad_quote.cad_quote.doctype.cad_quote_settings.cad_quote_settings import get_rate_card
from cad_quote.quote_request.analysis import EXPECTED_ERRORS, analyze_files, get_assembly_files

DOCTYPE = "CAD Quote Request"
SAVEPOINT = "cad_quote_run_request"
RESULT_TABLES = ("CAD Quote Assembly", "CAD Quote Part", "CAD Quote Flag")


def run_request(request_name: str):
	"""Parse and price a CAD Quote Request; every failure ends in status Failed, never Processing."""
	set_processing(request_name)
	frappe.db.savepoint(SAVEPOINT)
	try:
		process_request(request_name)
	except Exception as error:
		frappe.db.rollback(save_point=SAVEPOINT)
		fail_request(request_name, f"Unexpected error: {error}")
		frappe.log_error(
			f"CAD Quote Request {request_name} failed", reference_doctype=DOCTYPE, reference_name=request_name
		)
		commit_outside_tests()
		raise


def process_request(request_name: str):
	request = frappe.get_doc(DOCTYPE, request_name, for_update=True)
	card = get_rate_card()
	started = time.monotonic()
	try:
		request.rebuild(analyze_files(get_assembly_files(request.get_file_paths()), card))
	except EXPECTED_ERRORS as error:
		request.mark_failed(str(error), clear_rows=True)
	else:
		request.parse_seconds = time.monotonic() - started
		request.set_result(card)
	request.generated_on = now_datetime()
	request.save()


def set_processing(request_name: str):
	frappe.get_doc(DOCTYPE, request_name, for_update=True).db_set({"status": "Processing", "error": None})
	commit_outside_tests()


def fail_request(request_name: str, message: str):
	"""Mark Failed and drop result rows without running validation, which may be what failed."""
	frappe.db.set_value(DOCTYPE, request_name, {"status": "Failed", "error": message})
	for doctype in RESULT_TABLES:
		frappe.db.delete(doctype, {"parent": request_name, "parenttype": DOCTYPE})


def commit_outside_tests():
	"""Make the status visible to other sessions; tests keep their own transaction."""
	if not frappe.flags.in_test:
		frappe.db.commit()
