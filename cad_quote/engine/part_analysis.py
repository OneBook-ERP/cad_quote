import math

from cad_quote.engine.assembly import fingerprint
from cad_quote.engine.costing import cost_part
from cad_quote.engine.models import BomRow, DrawingFacts, Flag, PartInput, RateCard, SheetFeatures, SolidFacts

CAD_DENSITY_G_CC = 8.0
FEATURE_FIELDS = (
	"thickness_mm", "bends", "pierces", "cut_length_mm", "flat_area_mm2", "blank_length_mm", "blank_width_mm",
)


def get_part_sheet_weights(drawing: DrawingFacts) -> dict[str, float | None]:
	"""Net weight per BOM part from its PDF part sheet, None when the PDF has no sheet for it."""
	return {
		row.part_number: sheet.net_weight_g if (sheet := drawing.part_sheets.get(row.part_number)) else None
		for row in drawing.bom
	}


def normalize_material(material: str) -> str:
	"""Material text without case, spaces or hyphens, so "SS 304" equals "SS304"."""
	return "".join(material.split()).replace("-", "").upper()


def get_bom_row_flags(row: BomRow, card: RateCard) -> list[Flag]:
	"""Errors for BOM rows the v1 costing cannot price: child quantity above one or another material."""
	flags = []
	if row.quantity != 1:
		message = f"BOM quantity {row.quantity} not supported in v1 (part {row.part_number})"
		flags.append(Flag("UNSUPPORTED_BOM_QUANTITY", "error", message, row.part_number))
	if normalize_material(row.material) != normalize_material(card.material):
		message = f"material {row.material!r} is not the rate card's {card.material!r}; cannot price"
		flags.append(Flag("UNSUPPORTED_MATERIAL", "error", message, row.part_number))
	return flags


def get_net_weight(part_number: str, solid: SolidFacts, drawing: DrawingFacts) -> tuple[float, list[Flag]]:
	"""Part-sheet weight, else STEP volume at CAD density with an info flag."""
	sheet = drawing.part_sheets.get(part_number)
	if sheet is not None:
		return sheet.net_weight_g, []
	weight = solid.volume_mm3 * CAD_DENSITY_G_CC / 1000
	message = f"no part sheet in the PDF; net weight {weight:.2f} g from STEP volume at {CAD_DENSITY_G_CC} g/cc"
	return weight, [Flag("WEIGHT_FROM_STEP", "info", message, part_number)]


def get_estimate_flags(part_number: str, features: SheetFeatures) -> list[Flag]:
	"""Warn for blank and cut length values that are estimates rather than measurements."""
	flags = []
	blank_length, blank_width = features.blank_length_mm, features.blank_width_mm
	if "estimated" in (blank_length.confidence, blank_width.confidence):
		message = f"blank {blank_length.value} x {blank_width.value} mm estimated ({blank_length.source})"
		flags.append(Flag("BLANK_ESTIMATED", "warn", message, part_number))
	cut = features.cut_length_mm
	if cut.confidence == "estimated":
		message = f"cut length {cut.value} mm estimated ({cut.source})"
		flags.append(Flag("CUT_ESTIMATED", "warn", message, part_number))
	return flags


def get_non_finite_fields(features: SheetFeatures, net_weight_g: float, solid: SolidFacts) -> list[str]:
	"""Names of derived values, including the solid's volume and area, that are NaN or infinite."""
	values = {name: getattr(features, name).value for name in FEATURE_FIELDS}
	values.update(net_weight_g=net_weight_g, volume_mm3=solid.volume_mm3, area_mm2=solid.area_mm2)
	return [name for name, value in values.items() if not math.isfinite(value)]


def make_part_input(
	part_number: str, solid: SolidFacts, features: SheetFeatures, net_weight_g: float
) -> PartInput:
	"""PartInput from derived features; raises ValueError when the values are invalid."""
	return PartInput(
		part_number=part_number,
		thickness_mm=features.thickness_mm.value,
		blank_length_mm=features.blank_length_mm.value,
		blank_width_mm=features.blank_width_mm.value,
		net_weight_g=net_weight_g,
		cut_length_mm=features.cut_length_mm.value,
		pierces=features.pierces.value,
		bends=features.bends.value,
		geometry_hash=fingerprint(solid),
	)


def build_part_input(
	part_number: str, solid: SolidFacts, features: SheetFeatures, drawing: DrawingFacts, card: RateCard
) -> tuple[PartInput | None, list[Flag]]:
	"""Price inputs and flags for one matched part; None when an error flag stops it being priced."""
	if features.unsupported_reason:
		return None, [Flag("UNSUPPORTED_GEOMETRY", "error", features.unsupported_reason, part_number)]
	net_weight_g, flags = get_net_weight(part_number, solid, drawing)
	flags += get_estimate_flags(part_number, features)
	non_finite = get_non_finite_fields(features, net_weight_g, solid)
	if non_finite:
		message = f"non-finite derived values: {', '.join(non_finite)}"
		return None, [*flags, Flag("NON_FINITE_VALUE", "error", message, part_number)]
	try:
		part = make_part_input(part_number, solid, features, net_weight_g)
		cost_part(part, card)
	except ValueError as error:
		return None, [*flags, Flag("COST_INPUT_INVALID", "error", str(error), part_number)]
	return part, flags
