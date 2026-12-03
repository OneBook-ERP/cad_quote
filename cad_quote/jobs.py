import time

import frappe
from frappe.utils import now_datetime

from cad_quote.cad_quote.doctype.cad_quote_settings.cad_quote_settings import get_rate_card
from cad_quote.engine.models import AssemblyAnalysis, RateCard
from cad_quote.quote_request.analysis import EXPECTED_ERRORS, analyze_files, get_assembly_files
from cad_quote.quote_request.files import get_file_paths, get_files_digest, set_files_digest

DOCTYPE = "CAD Quote Request"
SAVEPOINT = "cad_quote_run_request"
RESULT_TABLES = ("CAD Quote Assembly", "CAD Quote Part", "CAD Quote Flag")
UPDATE_EVENT = "cad_quote_request_update"


def run_request(request_name: str):
	"""Parse and price a CAD Quote Request; every failure ends in status Failed, never Processing.

	An unexpected error is re-raised so the job runner logs it once.
	"""
	set_processing(request_name)
	frappe.db.savepoint(SAVEPOINT)
	try:
		process_request(request_name)
	except Exception as error:
		rollback_to_savepoint()
		fail_request(request_name, f"Unexpected error: {error}")
		publish_status(request_name, "Failed")
		commit_outside_tests()
		raise


def process_request(request_name: str):
	"""Parse without holding the row lock, then lock, re-check the status and write the result."""
	card = get_rate_card()
	started = time.monotonic()
	snapshot = frappe.get_doc(DOCTYPE, request_name)
	analyses, error = analyze_request(snapshot, card)
	request = frappe.get_doc(DOCTYPE, request_name, for_update=True)
	if request.status != "Processing":
		frappe.logger("cad_quote").warning(f"{request_name}: status is {request.status}; result dropped")
		return
	if error:
		request.mark_failed(error, clear_rows=True)
	else:
		request.rebuild(analyses)
		request.parse_seconds = time.monotonic() - started
		request.set_result(card)
	request.generated_on = now_datetime()
	set_files_digest(request, get_files_digest(snapshot))
	request.save()
	publish_status(request_name, request.status)


def analyze_request(request, card: RateCard) -> tuple[dict[str, AssemblyAnalysis] | None, str | None]:
	"""Analyses of the request's files, or the message of an expected parse error."""
	try:
		return analyze_files(get_assembly_files(get_file_paths(request)), card), None
	except EXPECTED_ERRORS as error:
		return None, str(error)


def set_processing(request_name: str):
	frappe.get_doc(DOCTYPE, request_name, for_update=True).db_set({"status": "Processing", "error": None})
	publish_status(request_name, "Processing")
	commit_outside_tests()


def publish_status(request_name: str, status: str):
	"""Tell open forms of the request its new status once the transaction commits."""
	frappe.publish_realtime(
		UPDATE_EVENT,
		{"name": request_name, "status": status},
		doctype=DOCTYPE,
		docname=request_name,
		after_commit=True,
	)


def rollback_to_savepoint():
	"""Undo the failed run; fall back to a full rollback if the savepoint itself is gone."""
	try:
		frappe.db.rollback(save_point=SAVEPOINT)
	except Exception:
		frappe.db.rollback()


def fail_request(request_name: str, message: str):
	"""Mark Failed and drop result rows without running validation, which may be what failed."""
	frappe.db.set_value(DOCTYPE, request_name, {"status": "Failed", "error": message})
	for doctype in RESULT_TABLES:
		frappe.db.delete(doctype, {"parent": request_name, "parenttype": DOCTYPE})


def commit_outside_tests():
	"""Make the status visible to other sessions; tests keep their own transaction."""
	if not frappe.flags.in_test:
		frappe.db.commit()  # nosemgrep: frappe-manual-commit - background job publishes its status to other sessions mid-run
