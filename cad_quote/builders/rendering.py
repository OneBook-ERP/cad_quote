import json

from frappe.utils import escape_html, fmt_money

from cad_quote.quote_request.rows import get_part_input

TIER_NOTE = (
	"Unit prices in INR. They hold when all assemblies on this quotation are ordered together, "
	"because they share setup."
)
MAX_FLAG_TEXT = 1000
SEVERITY_ORDER = {"error": 0, "warn": 1, "info": 2}


def get_tier_table(assembly_rows) -> str:
	"""Quantity-break table as HTML: one row per assembly, one unit-price column per quantity, the first (quoted) marked."""
	tiers = [(row.item_code, json.loads(row.tier_prices)) for row in assembly_rows]
	quantities = list(dict.fromkeys(quantity for _, prices in tiers for quantity in prices))
	labels = [
		f"Qty {quantity}" + (" (quoted)" if index == 0 else "") for index, quantity in enumerate(quantities)
	]
	header = "".join(f"<th>{escape_html(label)}</th>" for label in ["Assembly", *labels])
	rows = []
	for item_code, prices in tiers:
		cells = [item_code] + [
			fmt_money(prices[quantity]["quoted_unit_price"], 2) if quantity in prices else "-"
			for quantity in quantities
		]
		rows.append("<tr>" + "".join(f"<td>{escape_html(str(cell))}</td>" for cell in cells) + "</tr>")
	table = f"<table><thead><tr>{header}</tr></thead><tbody>{''.join(rows)}</tbody></table>"
	return f"{table}<p>{escape_html(TIER_NOTE)}</p>"


def get_material(request) -> str | None:
	"""Material of the rate card the request was priced with."""
	if not request.rate_card_snapshot:
		return None
	return json.loads(request.rate_card_snapshot).get("material")


def get_thickness_text(request, drawing_number: str) -> str | None:
	"""Distinct sheet thicknesses of an assembly's parts, overrides applied, e.g. `1.2 / 1.6 mm`."""
	parts = [row for row in request.parts if row.assembly == drawing_number]
	return format_thickness([get_part_input(row).thickness_mm for row in parts])


def format_thickness(values) -> str | None:
	distinct = sorted({round(value, 2) for value in values if value})
	return " / ".join(f"{value:g}" for value in distinct) + " mm" if distinct else None


def get_flag_text(flag_rows) -> str:
	"""`CODE: message` per line, deduplicated and capped; assembly flags first, then by severity."""
	lines = []
	ordered = sorted(flag_rows, key=lambda row: (bool(row.part_number), SEVERITY_ORDER.get(row.severity, 3)))
	for row in ordered:
		subject = f"{row.part_number} " if row.part_number else ""
		line = f"{row.code}: {subject}{row.message}"
		if line not in lines:
			lines.append(line)
	kept = []
	for index, line in enumerate(lines):
		if len("\n".join([*kept, line])) > MAX_FLAG_TEXT:
			kept.append(f"... {len(lines) - index} more flags on the CAD Quote Request")
			break
		kept.append(line)
	return "\n".join(kept)
