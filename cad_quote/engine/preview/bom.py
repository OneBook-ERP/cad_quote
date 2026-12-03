from pathlib import Path

from cad_quote.engine.drawing_pdf import parse_drawing_pdf
from cad_quote.engine.models import BomRow, DrawingFacts, MatchResult, SolidFacts
from cad_quote.engine.part_analysis import CAD_DENSITY_G_CC, get_part_sheet_weights
from cad_quote.engine.preview.checks import PreviewError, get_checked_path
from cad_quote.engine.preview.pdf_png import count_pdf_pages
from cad_quote.engine.preview.sandbox import run_in_sandbox
from cad_quote.engine.step_reader import match_solids_to_bom, read_step

COPY_VOLUME_TOLERANCE = 0.01


def get_copies(drawing: DrawingFacts, match: MatchResult, solids: list[SolidFacts]) -> dict[str, list[int]]:
	"""Unmatched solids taken as further instances of a BOM row with quantity > 1: equal volume within 1%."""
	free = [solid for solid in solids if solid.index in match.unmatched_solids]
	copies = {}
	for row in drawing.bom:
		original = match.matched.get(row.part_number)
		if original is None or row.quantity <= 1:
			continue
		tolerance = COPY_VOLUME_TOLERANCE * original.volume_mm3
		same = [solid for solid in free if abs(solid.volume_mm3 - original.volume_mm3) <= tolerance]
		taken = {solid.index for solid in same[: row.quantity - 1]}
		copies[row.part_number] = sorted(taken)
		free = [solid for solid in free if solid.index not in taken]
	return copies


def build_bom_preview(pdf_path: Path, step_path: Path | str | None = None) -> dict:
	"""In-process BOM match; call it only inside the sandbox (or from tests)."""
	drawing = parse_drawing_pdf(get_checked_path(pdf_path))
	match, copies = MatchResult(), {}
	if step_path is not None:
		solids = read_step(get_checked_path(Path(step_path)))
		match = match_solids_to_bom(solids, get_part_sheet_weights(drawing), CAD_DENSITY_G_CC)
		copies = get_copies(drawing, match, solids)
	copied = {index for indexes in copies.values() for index in indexes}
	return {
		"drawing_number": drawing.drawing_number,
		"revision": drawing.revision,
		"description": drawing.description,
		"rows": [get_row(row, drawing, match, copies.get(row.part_number, [])) for row in drawing.bom],
		"unmatched_solids": [index for index in match.unmatched_solids if index not in copied],
	}


def build_drawing_summary(pdf_path: Path, step_path: str | None = None) -> dict:
	"""Page count and matched BOM; a BOM that cannot be read keeps the page count and gives an error."""
	pages = count_pdf_pages(pdf_path)
	try:
		return {"pages": pages, "bom": build_bom_preview(pdf_path, step_path), "error": None}
	except PreviewError:
		raise
	except ValueError as error:
		return {"pages": pages, "bom": None, "error": f"BOM not read: {error}"}


def get_row(row: BomRow, drawing: DrawingFacts, match: MatchResult, copies: list[int]) -> dict:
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
		"solid_indexes": [solid.index, *copies] if solid else [],
		"match": get_match_kind(row.part_number, match),
	}


def get_match_kind(part_number: str, match: MatchResult) -> str | None:
	if part_number not in match.matched:
		return None
	return "elimination" if part_number in match.by_elimination else "mass"


def get_bom_preview(pdf_path: Path, step_path: Path | None) -> dict:
	"""Drawing BOM rows, each with the STEP solids it matches by mass (copies for quantity > 1); sandboxed."""
	step = str(get_checked_path(step_path).resolve()) if step_path is not None else None
	return run_in_sandbox("bom", get_checked_path(pdf_path), {"step_path": step})


def get_drawing_summary(pdf_path: Path, step_path: Path | None) -> dict:
	"""Page count plus get_bom_preview in one sandboxed run: {pages, bom, error}."""
	step = str(get_checked_path(step_path).resolve()) if step_path is not None else None
	return run_in_sandbox("drawing_summary", get_checked_path(pdf_path), {"step_path": step})
