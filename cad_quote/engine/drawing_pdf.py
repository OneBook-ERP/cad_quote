import re
from collections import Counter
from pathlib import Path

import pdfplumber

from cad_quote.engine.models import BomRow, DrawingFacts, PartSheet, RevisionEntry

PART_NUMBER = re.compile(r"\b[A-Z]{2,}\d+(?:-\d{3}){3}\b")
NUMBER = r"(\d+(?:\.\d+)?)"
SIZE = re.compile(rf"{NUMBER}\s*[xX]\s*{NUMBER}\s*[xX]\s*{NUMBER}")
DATE = re.compile(r"^\d{1,2}[/-]\d{1,2}[/-]\d{4}$")
WEIGHT = re.compile(rf"WEIGHT IN gm:-\s*{NUMBER}")
SHEET_SIZE = re.compile(rf"FINISHED SIZE:-\s*({NUMBER}\s*[xX]\s*{NUMBER}\s*[xX]\s*{NUMBER})")
SURFACE_AREA = re.compile(rf"SURFACE AREA:-\s*{NUMBER}")
ROW_REACH = 17
COLUMN_MARGIN = 8
HEADER_TOLERANCE = 3
TITLE_BLOCK_MIN_FONT = 10.5


class DrawingParseError(ValueError):
	"""The PDF is not a recognisable assembly drawing."""


def parse_drawing_pdf(path: Path) -> DrawingFacts:
	"""Read an assembly drawing PDF: BOM, revisions, and per-part sheets."""
	with pdfplumber.open(path) as pdf:
		assembly = next((page for page in pdf.pages if _find_header(page)), None)
		if assembly is None:
			raise DrawingParseError(f"{path}: no BOM table found")
		bom = _parse_bom(assembly)
		number, revision, description = _parse_title_block(assembly)
		revisions = _parse_revisions(assembly)
		_check_revision(revision, revisions)
		known = {row.part_number for row in bom}
		sheets = [_parse_part_sheet(page, known) for page in pdf.pages if page is not assembly]
		return DrawingFacts(
			drawing_number=number,
			revision=revision,
			description=description,
			assembly_weight_g=_first_float(WEIGHT, assembly.extract_text()),
			bom=bom,
			revisions=revisions,
			part_sheets=_merge_sheets([sheet for sheet in sheets if sheet]),
		)


def _check_revision(revision: str, revisions: list[RevisionEntry]) -> None:
	latest = max(entry.revision for entry in revisions)
	if revision != latest:
		raise DrawingParseError(f"title block revision {revision} != latest table revision {latest}")


def _merge_sheets(sheets: list[PartSheet]) -> dict[str, PartSheet]:
	"""Index sheets by part; a duplicate keeps the fuller one unless weights conflict."""
	merged: dict[str, PartSheet] = {}
	for sheet in sheets:
		previous = merged.get(sheet.part_number)
		if previous and previous.net_weight_g != sheet.net_weight_g:
			raise DrawingParseError(f"{sheet.part_number}: conflicting part sheet weights")
		if previous is None or _filled(sheet) > _filled(previous):
			merged[sheet.part_number] = sheet
	return merged


def _filled(sheet: PartSheet) -> int:
	return sum(value is not None for value in (sheet.finished_size, sheet.surface_area_mm2))


def _first_float(pattern: re.Pattern, text: str) -> float | None:
	match = pattern.search(text)
	return float(match.group(1)) if match else None


def _parse_size(text: str) -> tuple[float, float, float] | None:
	match = SIZE.search(text.replace(" ", ""))
	return tuple(float(value) for value in match.groups()) if match else None


def _find_header(page) -> dict | None:
	"""Locate the BOM header words, keyed by lower-case column name."""
	words = page.extract_words()
	anchor = next((w for w in words if w["text"] == "DESCRIPTION"), None)
	if anchor is None:
		return None
	line = [w for w in words if abs(w["top"] - anchor["top"]) < HEADER_TOLERANCE]
	header = {}
	for word in sorted(line, key=lambda w: w["x0"]):
		key = word["text"].lower().rstrip("0123456789")
		header.setdefault(key, word)
	needed = ("item", "revision", "description", "stdormnf", "material", "surface", "finishedsize", "qty.")
	if not all(key in header for key in needed) or "treatment" not in header:
		return None
	return header


def _column(header: dict, first: str, last: str | None = None) -> tuple[float, float]:
	return header[first]["x0"] - COLUMN_MARGIN, header[last or first]["x1"] + COLUMN_MARGIN


def _in_column(word: dict, bounds: tuple[float, float]) -> bool:
	return bounds[0] <= (word["x0"] + word["x1"]) / 2 <= bounds[1]


def _cell_text(words: list[dict], bounds: tuple[float, float]) -> str:
	cell = sorted((w for w in words if _in_column(w, bounds)), key=lambda w: (round(w["top"]), w["x0"]))
	return " ".join(w["text"] for w in cell)


def _parse_bom(page) -> list[BomRow]:
	header = _find_header(page)
	words = [w for w in page.extract_words() if w["top"] > header["item"]["bottom"]]
	anchors = [w for w in words if PART_NUMBER.fullmatch(w["text"]) and w["x0"] < header["revision"]["x0"]]
	rows: dict[int, list[dict]] = {id(a): [] for a in anchors}
	for word in words:
		nearest = min(anchors, key=lambda a: abs(a["top"] - word["top"]), default=None)
		if nearest and abs(nearest["top"] - word["top"]) <= ROW_REACH:
			rows[id(nearest)].append(word)
	bom = [_build_row(a, rows[id(a)], header) for a in sorted(anchors, key=lambda a: a["top"])]
	if not bom:
		raise DrawingParseError("BOM table has no part rows")
	return bom


def _build_row(anchor: dict, words: list[dict], header: dict) -> BomRow:
	line = [w for w in words if abs(w["top"] - anchor["top"]) < HEADER_TOLERANCE]
	items = [w for w in line if w["x1"] < anchor["x0"] and w["text"].isdigit()]
	revisions = [w for w in line if w["x0"] > anchor["x1"]]
	if not items or not revisions:
		raise DrawingParseError(f"{anchor['text']}: item number or revision missing")
	item, revision = items[-1], min(revisions, key=lambda w: w["x0"])
	supply_bounds = _column(header, "stdormnf")
	description_words = [
		w for w in words
		if w["x0"] > revision["x1"] and w["x1"] < supply_bounds[0] + COLUMN_MARGIN
		and re.search(r"[A-Za-z]", w["text"])
	]
	size = _parse_size(_cell_text(words, _column(header, "finishedsize")))
	if size is None:
		raise DrawingParseError(f"{anchor['text']}: unreadable finished size")
	return BomRow(
		item_no=int(item["text"]),
		part_number=anchor["text"],
		revision=revision["text"],
		description=" ".join(w["text"] for w in sorted(description_words, key=lambda w: (round(w["top"]), w["x0"]))),
		supply=_cell_text(words, supply_bounds),
		material=_cell_text(words, _column(header, "material")),
		surface_treatment=_cell_text(words, _column(header, "surface", "treatment")),
		thickness_mm=size[0],
		width_mm=size[1],
		length_mm=size[2],
		quantity=_parse_quantity(anchor["text"], _cell_text(words, _column(header, "qty."))),
	)


def _parse_quantity(part_number: str, text: str) -> int:
	if not re.fullmatch(r"\d+(?:\.0+)?", text):
		raise DrawingParseError(f"{part_number}: unreadable quantity {text!r}")
	return int(float(text))


def _parse_title_block(page) -> tuple[str, str, str]:
	"""Read drawing number, revision and description from the large-font title block."""
	block = page.filter(
		lambda o: o["object_type"] != "char"
		or (o["size"] >= TITLE_BLOCK_MIN_FONT and o["top"] > page.height * 0.8 and o["x0"] > page.width * 0.7)
	)
	lines = [line.strip() for line in (block.extract_text() or "").splitlines() if line.strip()]
	numbers = [l for l in lines if re.fullmatch(r"[A-Z]+\d+(?:-\d{3}){3}", l)]
	revisions = [l for l in lines if re.fullmatch(r"[A-Z]", l)]
	descriptions = [l for l in lines if l not in numbers + revisions and not re.fullmatch(r"[A-Z]+\d+", l)]
	if len(numbers) != 1 or len(revisions) != 1 or not descriptions:
		raise DrawingParseError(f"title block unreadable: {lines}")
	suffix = re.search(r"(?<![\w-])\d-\d{3}-\d{3}-\d{3}\b", page.extract_text() or "")
	if suffix is None or not numbers[0].endswith(suffix.group()[1:]):
		raise DrawingParseError(f"title block drawing number {numbers[0]} not confirmed by page text")
	return numbers[0], revisions[0], " ".join(descriptions)


def _parse_revisions(page) -> list[RevisionEntry]:
	words = page.extract_words()
	labels = {w["text"]: w for w in words if w["text"] in ("DCR", "DATE", "REV.", "DRAWNBY")}
	if not {"DCR", "DATE", "REV.", "DRAWNBY"} <= labels.keys():
		raise DrawingParseError("revision table header not found")
	dates = [
		w for w in words
		if DATE.match(w["text"]) and w["top"] < labels["DCR"]["top"]
		and abs(w["x0"] - labels["DATE"]["x0"]) < 20
	]
	table = [w for w in words if w["top"] < labels["DCR"]["top"]]
	if not dates:
		raise DrawingParseError("revision table has no rows")
	return [_build_revision(date, table, labels) for date in sorted(dates, key=lambda w: w["top"], reverse=True)]


def _build_revision(date: dict, table: list[dict], labels: dict) -> RevisionEntry:
	line = [w for w in table if abs(w["top"] - date["top"]) < HEADER_TOLERANCE]
	letters = [w for w in line if abs(w["x0"] - labels["REV."]["x0"]) < 20 and len(w["text"]) == 1]
	if not letters:
		raise DrawingParseError(f"revision row dated {date['text']}: revision letter missing")
	letter = letters[0]
	dcr = [w["text"] for w in line if w["x1"] < letter["x0"]]
	comment_words = [
		w for w in table
		if w["x0"] >= date["x1"] and w["x0"] < labels["DRAWNBY"]["x0"] - 5
		and abs(w["top"] - date["top"]) <= ROW_REACH
		and _owns(w, date, table, labels)
	]
	comment = " ".join(w["text"] for w in sorted(comment_words, key=lambda w: (round(w["top"]), w["x0"])))
	return RevisionEntry(" ".join(dcr) or None, letter["text"], date["text"], comment)


def _owns(word: dict, date: dict, table: list[dict], labels: dict) -> bool:
	"""True when this date is the nearest revision row to the word."""
	rival_dates = [
		w for w in table if DATE.match(w["text"]) and abs(w["x0"] - labels["DATE"]["x0"]) < 20
	]
	return min(rival_dates, key=lambda d: abs(d["top"] - word["top"])) is date


def _parse_part_sheet(page, known: set[str]) -> PartSheet | None:
	text = page.extract_text() or ""
	size = SHEET_SIZE.search(text)
	weight = _first_float(WEIGHT, text)
	if size is None or weight is None:
		return None
	candidates = Counter(PART_NUMBER.findall(text))
	part_number = next((p for p, _ in candidates.most_common() if p in known), None)
	if part_number is None:
		return None
	return PartSheet(part_number, weight, _parse_size(size.group(1)), _first_float(SURFACE_AREA, text))
