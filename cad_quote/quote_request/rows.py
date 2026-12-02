import json
import math
from collections import defaultdict

from cad_quote.engine.models import AssemblyAnalysis, Flag, PartInput

PART_INPUTS = {
	"thickness": "thickness_mm",
	"blank_length": "blank_length_mm",
	"blank_width": "blank_width_mm",
	"cut_length_mm": "cut_length_mm",
	"pierces": "pierces",
	"bends": "bends",
}
INTEGER_INPUTS = ("pierces", "bends")
PRICE_TOLERANCE = 0.005
# Flags the Item/BOM and Quotation builders own: cleared on every build and before every pricing run.
QUOTATION_FLAGS = ("NO_TAX_TEMPLATE", "TAX_TEMPLATE_UNDETERMINED", "PREVIOUS_REVISION_QUOTED")
BUILDER_FLAGS = (
	"HSN_MISSING",
	"SHEET_ITEM_MISSING",
	"BOM_NOT_DEFAULT",
	"BOM_REPLACED",
	"BOM_KEPT",
	"ITEM_GEOMETRY_CHANGED",
	"ITEM_SHARED_ACROSS_CUSTOMERS",
	"PREVIEW_IMAGE_FAILED",
	*QUOTATION_FLAGS,
)


def parse_override(value, label: str, is_integer: bool = False) -> float | int | None:
	"""Override text as a non-negative number; blank means no override."""
	text = "" if value is None else str(value).strip()
	if not text:
		return None
	try:
		number = float(text)
	except ValueError:
		raise ValueError(f"{label} must be a number, got {text!r}") from None
	if not math.isfinite(number) or number < 0:
		raise ValueError(f"{label} must be a non-negative number, got {text!r}")
	if not is_integer:
		return number
	if not number.is_integer():
		raise ValueError(f"{label} must be a whole number, got {text!r}")
	return int(number)


def get_part_override(row, field: str) -> float | int | None:
	return parse_override(
		row.get(f"{field}_override"), f"{row.part_number} {field} override", field in INTEGER_INPUTS
	)


def get_weld_override(row) -> float | None:
	return parse_override(row.weld_override, f"{row.drawing_number} weld override")


def get_part_input(row) -> PartInput:
	"""Engine input from a part row; overrides win over derived values."""
	values = {}
	for field, attribute in PART_INPUTS.items():
		override = get_part_override(row, field)
		values[attribute] = row.get(field) if override is None else override
	return PartInput(
		part_number=row.part_number,
		net_weight_g=row.net_weight_g,
		geometry_hash=row.geometry_hash or None,
		**values,
	)


def get_assembly_row(analysis: AssemblyAnalysis) -> dict:
	weld = analysis.weld_length
	drawing = analysis.drawing
	return {
		"drawing_number": drawing.drawing_number,
		"revision": drawing.revision,
		"description": drawing.description,
		"weld_estimated_length": weld.value if weld else None,
		"engine_confidence": json.dumps({"weld": weld.confidence if weld else None}),
	}


def get_part_row(analysis: AssemblyAnalysis, part: PartInput) -> dict:
	features = analysis.part_features[part.part_number]
	bom_row = next(row for row in analysis.drawing.bom if row.part_number == part.part_number)
	has_part_sheet = part.part_number in analysis.drawing.part_sheets
	row = {
		"part_number": part.part_number,
		"revision": bom_row.revision,
		"description": bom_row.description,
		"assembly": analysis.drawing.drawing_number,
		"geometry_hash": part.geometry_hash,
		"net_weight_g": part.net_weight_g,
		"weight_source": "PDF part sheet" if has_part_sheet else "STEP volume",
	}
	confidence = {}
	for field, attribute in PART_INPUTS.items():
		row[field] = getattr(part, attribute)
		confidence[field] = getattr(features, attribute).confidence
	row["engine_confidence"] = json.dumps(confidence)
	return row


def get_flag_row(flag: Flag, assembly: str | None) -> dict:
	return {
		"code": flag.code,
		"severity": flag.severity,
		"message": flag.message,
		"part_number": flag.part_number,
		"assembly": assembly,
	}


def get_override_flag_row(assembly: str, part_number: str | None, label: str, derived, override) -> dict:
	message = f"{label} overridden: derived {derived}, used {override}"
	return get_flag_row(Flag("OVERRIDE_APPLIED", "info", message, part_number), assembly)


def get_error_flag_summary(flags) -> str:
	"""One line per assembly listing its error flag codes; empty when none."""
	codes = defaultdict(set)
	for row in flags:
		if row.severity == "error":
			codes[row.assembly].add(row.code)
	return "; ".join(
		f"{assembly}: refused to price; error flags: {', '.join(sorted(found))}"
		for assembly, found in codes.items()
	)


def get_engine_confidence(row) -> dict:
	return json.loads(row.engine_confidence or "{}")


def get_stale_price_assemblies(assembly_rows, quantities: list[int]) -> list[str]:
	"""Assemblies whose tier prices are not for these quantities or whose quoted price is not the first tier."""
	expected = {str(quantity) for quantity in quantities}
	stale = []
	for row in assembly_rows:
		tiers = json.loads(row.tier_prices or "{}")
		first = (tiers.get(str(quantities[0])) or {}).get("quoted_unit_price")
		if (
			set(tiers) != expected
			or first is None
			or abs(first - (row.quoted_unit_price or 0)) > PRICE_TOLERANCE
		):
			stale.append(row.drawing_number)
	return stale
