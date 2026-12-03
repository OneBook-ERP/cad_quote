import frappe
from frappe.query_builder import Order
from frappe.utils import flt, fmt_money

from cad_quote.engine.models import Flag


def find_previous_revision(
	drawing_no: str, revision: str, exclude_quotation: str | None = None
) -> dict | None:
	"""Latest draft or submitted Quotation line of another revision of the drawing, by date then creation.

	Returns revision, rate, qty, quotation, date and docstatus.
	"""
	quotation = frappe.qb.DocType("Quotation")
	line = frappe.qb.DocType("Quotation Item")
	item = frappe.qb.DocType("Item")
	query = (
		frappe.qb.from_(line)
		.join(quotation)
		.on(line.parent == quotation.name)
		.join(item)
		.on(item.name == line.item_code)
		.select(
			item.cq_revision.as_("revision"),
			line.base_rate.as_("rate"),
			line.qty,
			quotation.name.as_("quotation"),
			quotation.transaction_date.as_("date"),
			quotation.docstatus,
		)
		.where(line.parenttype == "Quotation")
		.where(quotation.docstatus < 2)
		.where(item.cq_drawing_no == drawing_no)
		.where(item.cq_revision != revision)
		.orderby(quotation.transaction_date, order=Order.desc)
		.orderby(quotation.creation, order=Order.desc)
		.limit(1)
	)
	if exclude_quotation:
		query = query.where(quotation.name != exclude_quotation)
	rows = query.run(as_dict=True)
	return dict(rows[0]) if rows else None


def get_previous_revision_flag(assembly_row, exclude_quotation: str | None) -> Flag | None:
	"""Info flag comparing this assembly's first-quantity price with the last quote of another revision."""
	previous = find_previous_revision(assembly_row.drawing_number, assembly_row.revision, exclude_quotation)
	if not previous:
		return None
	price = flt(assembly_row.quoted_unit_price)
	draft = "draft " if previous["docstatus"] == 0 else ""
	message = (
		f"Rev {previous['revision']} quoted at {format_inr(previous['rate'])} for qty {previous['qty']:g} "
		f"on {previous['date']} ({draft}{previous['quotation']}); this quote {format_inr(price)}"
	)
	if flt(previous["rate"]):
		message += f" ({(price - flt(previous['rate'])) / flt(previous['rate']) * 100:+.1f}%)"
	return Flag("PREVIOUS_REVISION_QUOTED", "info", message)


def format_inr(amount: float) -> str:
	return f"₹{fmt_money(amount, 2)}"
