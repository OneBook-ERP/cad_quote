from dataclasses import dataclass
from pathlib import Path

import openpyxl

PART_COLUMNS = {
	"part_number": "Part no.",
	"assembly": "Assembly",
	"thickness_mm": "Thk (mm)",
	"flat_length_mm": "Flat L (mm)",
	"flat_width_mm": "Flat W (mm)",
	"net_weight_g": "Net wt (g)",
	"cut_length_mm": "Cut length (mm)",
	"pierces": "Pierces",
	"bends": "Bends",
}
ASSEMBLY_ROWS = {
	"weld_mm": "Weld length",
	"unit_price": "Unit price",
	"quoted_unit_price": "Quoted unit price",
}


@dataclass(frozen=True)
class WorkbookPart:
	"""One row of the quote workbook's Cost breakup sheet."""

	part_number: str
	assembly: str
	thickness_mm: float
	flat_length_mm: float
	flat_width_mm: float
	net_weight_g: float
	cut_length_mm: float
	pierces: int
	bends: int

	@property
	def blank_area_mm2(self) -> float:
		return self.flat_length_mm * self.flat_width_mm


@dataclass(frozen=True)
class WorkbookAssembly:
	"""One assembly column of the quote workbook's Quote summary sheet."""

	weld_mm: float
	unit_price: float
	quoted_unit_price: float


@dataclass(frozen=True)
class Workbook:
	parts: dict[str, WorkbookPart]
	assemblies: dict[str, WorkbookAssembly]


def find_workbook(directory: Path) -> Path:
	"""The single .xlsx quote workbook in a directory."""
	found = [path for path in Path(directory).iterdir() if path.suffix.lower() == ".xlsx"]
	if len(found) != 1:
		raise ValueError(f"{directory}: expected exactly one .xlsx workbook, found {len(found)}")
	return found[0]


def _require_values(sheet_name: str, row: dict) -> dict:
	missing = [name for name, value in row.items() if value is None]
	if missing:
		raise ValueError(f"{sheet_name}: no cached value for {', '.join(missing)}; open and save in Excel")
	return row


def read_parts(sheet) -> dict[str, WorkbookPart]:
	"""Cost breakup rows keyed by part number, columns found by header text."""
	rows = sheet.iter_rows(values_only=True)
	header = next(rows)
	positions = {name: header.index(label) for name, label in PART_COLUMNS.items()}
	parts = {}
	for values in rows:
		if values[positions["part_number"]] is None:
			continue
		part = WorkbookPart(**_require_values(sheet.title, {name: values[at] for name, at in positions.items()}))
		parts[part.part_number] = part
	return parts


def read_assemblies(sheet) -> dict[str, WorkbookAssembly]:
	"""Quote summary columns keyed by assembly drawing number, rows found by label prefix."""
	labelled = {row[0]: row[1:] for row in sheet.iter_rows(values_only=True) if isinstance(row[0], str)}
	numbers = [number for number in labelled["Cost head"] if number]
	assemblies = {}
	for column, number in enumerate(numbers):
		row = {name: _labelled_value(labelled, prefix, column) for name, prefix in ASSEMBLY_ROWS.items()}
		assemblies[number] = WorkbookAssembly(**_require_values(sheet.title, row))
	return assemblies


def _labelled_value(labelled: dict[str, tuple], prefix: str, column: int):
	matches = [label for label in labelled if label.startswith(prefix)]
	if len(matches) != 1:
		raise ValueError(f"Quote summary: expected one row starting {prefix!r}, found {matches}")
	return labelled[matches[0]][column]


def read_workbook(path: Path) -> Workbook:
	"""Workbook inputs (Cost breakup) and roll-ups (Quote summary) from cached cell values."""
	book = openpyxl.load_workbook(path, data_only=True)
	return Workbook(read_parts(book["Cost breakup"]), read_assemblies(book["Quote summary"]))
