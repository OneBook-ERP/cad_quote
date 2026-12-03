import frappe
from frappe import _
from frappe.query_builder import Order

STATES = {1: "submitted", 2: "cancelled"}


def find_draft_quotation(request) -> str | None:
	"""The request's draft Quotation by locking reads only, so a waiting second click sees the first one.

	The link wins, following amendments of a cancelled link; without a link, the newest draft holding a
	line of this request. A submitted or cancelled Quotation is refused.
	"""
	if request.quotation:
		name, docstatus = get_linked_quotation(request.quotation)
		if docstatus is not None:
			if docstatus != 0:
				frappe.throw(
					_(
						"Quotation {0} is already {1}; cancel/amend it manually or create a new request."
					).format(name, _(STATES[docstatus])),
					frappe.ValidationError,
				)
			return name
	return find_draft_by_lines(request.name)


def get_linked_quotation(name: str) -> tuple[str, int | None]:
	"""The Quotation and its docstatus, moving from a cancelled one to its amendment; None when missing."""
	docstatus = get_locked_docstatus(name)
	while docstatus == 2:
		amendment = frappe.db.get_value("Quotation", {"amended_from": name}, "name", for_update=True)
		if not amendment:
			break
		name, docstatus = amendment, get_locked_docstatus(amendment)
	return name, docstatus


def get_locked_docstatus(name: str) -> int | None:
	return frappe.db.get_value("Quotation", name, "docstatus", for_update=True)


def find_draft_by_lines(request_name: str) -> str | None:
	quotation = frappe.qb.DocType("Quotation")
	line = frappe.qb.DocType("Quotation Item")
	rows = (
		frappe.qb.from_(quotation)
		.join(line)
		.on(line.parent == quotation.name)
		.select(quotation.name)
		.where(line.parenttype == "Quotation")
		.where(line.cq_request == request_name)
		.where(quotation.docstatus == 0)
		.orderby(quotation.creation, order=Order.desc)
		.limit(1)
		.for_update()
		.run()
	)
	return rows[0][0] if rows else None
