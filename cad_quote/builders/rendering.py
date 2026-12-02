import json

from frappe.utils import escape_html, fmt_money

TIER_COLUMNS = ("Assembly", "Quantity", "Unit price (INR)")
MAX_FLAG_TEXT = 1000
TIER_NOTE = (
	"Unit prices hold when all assemblies on this quotation are ordered together, because they share setup."
)
SEVERITY_ORDER = {"error": 0, "warn": 1, "info": 2}


def get_tier_table(assembly_rows) -> str:
	"""Quantity-break table of every assembly, as HTML."""
	header = "".join(f"<th>{escape_html(column)}</th>" for column in TIER_COLUMNS)
	rows = []
	for row in assembly_rows:
		for quantity, prices in json.loads(row.tier_prices).items():
			cells = (row.item_code, quantity, fmt_money(prices["quoted_unit_price"], 2))
			rows.append("<tr>" + "".join(f"<td>{escape_html(str(cell))}</td>" for cell in cells) + "</tr>")
	table = f"<table><thead><tr>{header}</tr></thead><tbody>{''.join(rows)}</tbody></table>"
	return f"{table}<p>{escape_html(TIER_NOTE)}</p>"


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
