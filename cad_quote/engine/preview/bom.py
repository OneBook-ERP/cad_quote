from pathlib import Path

from cad_quote.engine.drawing_pdf import parse_drawing_pdf
from cad_quote.engine.models import BomRow, DrawingFacts, MatchResult
from cad_quote.engine.part_analysis import CAD_DENSITY_G_CC, get_part_sheet_weights
from cad_quote.engine.preview.checks import get_checked_path
from cad_quote.engine.step_reader import match_solids_to_bom, read_step


def get_bom_preview(pdf_path: Path, step_path: Path | None) -> dict:
	"""Drawing BOM rows, each with the STEP solid index it matches by mass (None when unmatched)."""
	drawing = parse_drawing_pdf(get_checked_path(pdf_path))
	match = MatchResult()
	if step_path is not None:
		solids = read_step(get_checked_path(step_path))
		match = match_solids_to_bom(solids, get_part_sheet_weights(drawing), CAD_DENSITY_G_CC)
	return {
		"drawing_number": drawing.drawing_number,
		"revision": drawing.revision,
		"description": drawing.description,
		"rows": [get_row(row, drawing, match) for row in drawing.bom],
		"unmatched_solids": match.unmatched_solids,
	}


def get_row(row: BomRow, drawing: DrawingFacts, match: MatchResult) -> dict:
	solid = match.matched.get(row.part_number)
	sheet = drawing.part_sheets.get(row.part_number)
	return {
		"item_no": row.item_no,
		"part_number": row.part_number,
		"revision": row.revision,
		"description": row.description,
		"quantity": row.quantity,
		"thickness_mm": row.thickness_mm,
		"net_weight_g": sheet.net_weight_g if sheet else None,
		"solid_index": solid.index if solid else None,
		"match": get_match_kind(row.part_number, match),
	}


def get_match_kind(part_number: str, match: MatchResult) -> str | None:
	if part_number not in match.matched:
		return None
	return "elimination" if part_number in match.by_elimination else "mass"
