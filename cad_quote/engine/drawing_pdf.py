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
		number, revision, description = _parse_title_block(assembly, bom)
		known = {row.part_number for row in bom}
		sheets = (_parse_part_sheet(page, known) for page in pdf.pages if page is not assembly)
		return DrawingFacts(
			drawing_number=number,
			revision=revision,
			description=description,
			assembly_weight_g=_first_float(WEIGHT, assembly.extract_text()),
			bom=bom,
			revisions=_parse_revisions(assembly),
			part_sheets={sheet.part_number: sheet for sheet in sheets if sheet},
		)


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
	return [_build_row(a, rows[id(a)], header) for a in sorted(anchors, key=lambda a: a["top"])]


def _build_row(anchor: dict, words: list[dict], header: dict) -> BomRow:
	line = [w for w in words if abs(w["top"] - anchor["top"]) < HEADER_TOLERANCE]
	item = next(w for w in line if w["x1"] < anchor["x0"])
	revision = min((w for w in line if w["x0"] > anchor["x1"]), key=lambda w: w["x0"])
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
		quantity=int(float(_cell_text(words, _column(header, "qty.")))),
	)


def _parse_title_block(page, bom: list[BomRow]) -> tuple[str, str, str]:
	"""Read drawing number, revision and description from the large-font title block."""
	block = page.filter(
		lambda o: o["object_type"] != "char"
		or (o["size"] >= TITLE_BLOCK_MIN_FONT and o["top"] > page.height * 0.8 and o["x0"] > page.width * 0.7)
	)
	lines = [line.strip() for line in (block.extract_text() or "").splitlines()]
	number = next((l for l in lines if re.fullmatch(r"[A-Z]+\d+(?:-\d{3}){3}", l) and l != bom[0].part_number), None)
	revision = next((l for l in lines if re.fullmatch(r"[A-Z]", l)), None)
	description = next((l for l in lines if l and l not in (number, revision) and not re.fullmatch(r"[A-Z]+\d+", l)), "")
	if number is None or revision is None:
		raise DrawingParseError("title block: drawing number or revision not found")
	return number, revision, description


def _parse_revisions(page) -> list[RevisionEntry]:
	words = page.extract_words()
	labels = {w["text"]: w for w in words if w["text"] in ("DCR", "DATE", "REV.", "DRAWNBY")}
	if not {"DCR", "DATE", "REV.", "DRAWNBY"} <= labels.keys():
		return []
	dates = [
		w for w in words
		if DATE.match(w["text"]) and w["top"] < labels["DCR"]["top"]
		and abs(w["x0"] - labels["DATE"]["x0"]) < 20
	]
	table = [w for w in words if w["top"] < labels["DCR"]["top"]]
	return [_build_revision(date, table, labels) for date in sorted(dates, key=lambda w: w["top"], reverse=True)]


def _build_revision(date: dict, table: list[dict], labels: dict) -> RevisionEntry:
	line = [w for w in table if abs(w["top"] - date["top"]) < HEADER_TOLERANCE]
	letter = next(w for w in line if abs(w["x0"] - labels["REV."]["x0"]) < 20 and len(w["text"]) == 1)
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
