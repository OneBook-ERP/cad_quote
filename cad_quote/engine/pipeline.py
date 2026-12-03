import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

from cad_quote.engine.assembly import estimate_weld_length, find_duplicate_groups
from cad_quote.engine.costing import AssemblyRequest, price_request
from cad_quote.engine.drawing_pdf import parse_drawing_pdf
from cad_quote.engine.dxf_reader import DxfReadError, read_dxf
from cad_quote.engine.models import (
	AssemblyAnalysis,
	AssemblyFiles,
	AssemblyPrice,
	Derived,
	DrawingFacts,
	DxfFacts,
	Flag,
	MatchResult,
	RateCard,
	SheetFeatures,
	SolidFacts,
)
from cad_quote.engine.part_analysis import (
	CAD_DENSITY_G_CC,
	build_part_input,
	get_bom_row_flags,
	get_part_sheet_weights,
)
from cad_quote.engine.sheet_metal import analyze_sheet_metal
from cad_quote.engine.step_reader import match_solids_to_bom, read_step

DEFAULT_CARD = RateCard()
FILE_KINDS = {".pdf": "pdf", ".step": "step", ".stp": "step", ".dxf": "dxf"}


def group_by_assembly(paths: Iterable[Path]) -> dict[str, AssemblyFiles]:
	"""Group PDF/STEP/DXF files by base name; other files are ignored, two files of one kind raise."""
	found: dict[str, dict[str, Path]] = defaultdict(dict)
	for item in paths:
		path = Path(item)
		kind = FILE_KINDS.get(path.suffix.lower())
		if kind is None:
			continue
		if kind in found[path.stem]:
			raise ValueError(f"{path.stem}: two {kind} files ({found[path.stem][kind].name}, {path.name})")
		found[path.stem][kind] = path
	return {name: AssemblyFiles(name, **files) for name, files in sorted(found.items())}


def analyze_assembly(files: AssemblyFiles, card: RateCard = DEFAULT_CARD) -> AssemblyAnalysis:
	"""Derive part inputs and review flags from one assembly's files; card validates the cost inputs.

	Raises ValueError (no PDF), DrawingParseError (unreadable PDF) and StepReadError (unreadable STEP);
	callers report these as a failed analysis, never a price. An unreadable DXF is only a warning.
	A flat-pattern DXF is only recorded: overriding a part's cut data needs part-level DXF files (out of scope).
	"""
	if files.pdf is None:
		raise ValueError(f"{files.base_name}: no drawing PDF")
	drawing = parse_drawing_pdf(files.pdf)
	dxf, dxf_flags = read_optional_dxf(files.dxf)
	if files.step is None:
		missing = Flag("MISSING_STEP", "error", "no STEP file; part inputs cannot be derived")
		analysis = AssemblyAnalysis(drawing, [], {}, None, [], [missing])
	else:
		analysis = analyze_parts(drawing, read_step(files.step), card)
	return replace(analysis, dxf=dxf, flags=[*analysis.flags, *dxf_flags])


def analyze_parts(
	drawing: DrawingFacts, solids: list[SolidFacts], card: RateCard = DEFAULT_CARD
) -> AssemblyAnalysis:
	"""Match already-read solids to the BOM and derive each part's price inputs."""
	match = match_solids_to_bom(solids, get_part_sheet_weights(drawing), CAD_DENSITY_G_CC)
	features = {part: analyze_sheet_metal(solid) for part, solid in match.matched.items()}
	flags = get_match_flags(match, has_multiple_quantity=any(row.quantity > 1 for row in drawing.bom))
	parts = []
	for row in drawing.bom:
		row_flags = get_bom_row_flags(row, card)
		flags += row_flags
		if row_flags or row.part_number not in match.matched:
			continue
		part, part_flags = build_part_input(
			row.part_number, match.matched[row.part_number], features[row.part_number], drawing, card
		)
		flags += part_flags
		if part is not None:
			parts.append(part)
	weld_length, weld_flags = get_weld_length(match.matched, features)
	hashes = {part.part_number: part.geometry_hash for part in parts}
	return AssemblyAnalysis(
		drawing, parts, features, weld_length, find_duplicate_groups(hashes), [*flags, *weld_flags]
	)


def get_match_flags(match: MatchResult, has_multiple_quantity: bool = False) -> list[Flag]:
	"""Flags for parts matched by elimination and for solids or parts left unmatched."""
	extra = "; may be a further instance of a BOM row with quantity > 1" if has_multiple_quantity else ""
	return [
		*(
			Flag("MATCHED_BY_ELIMINATION", "warn", "no part-sheet weight; matched to the one leftover solid", part)
			for part in match.by_elimination
		),
		*(
			Flag("UNMATCHED_SOLID", "error", f"STEP solid {index} matches no BOM part by mass{extra}")
			for index in match.unmatched_solids
		),
		*(
			Flag("UNMATCHED_PART", "error", "no STEP solid matches this BOM part", part)
			for part in match.unmatched_parts
		),
	]


def get_weld_length(
	solids: dict[str, SolidFacts], features: dict[str, SheetFeatures]
) -> tuple[Derived, list[Flag]]:
	"""Contact-edge weld estimate over the supported parts, flagged for review."""
	thickness = {part: feature.thickness_mm.value for part, feature in features.items() if feature.thickness_mm}
	weld = estimate_weld_length({part: solids[part] for part in thickness}, thickness)
	if not math.isfinite(weld.value):
		return weld, [Flag("NON_FINITE_VALUE", "error", f"weld length estimate is {weld.value}")]
	message = f"weld length {weld.value} mm is an estimate ({weld.source}); confirm or enter it"
	return weld, [Flag("WELD_ESTIMATED", "warn", message)]


def read_optional_dxf(path: Path | None) -> tuple[DxfFacts | None, list[Flag]]:
	"""Classify the optional DXF; unreadable warns, a drawing rather than a flat pattern is noted."""
	if path is None:
		return None, []
	try:
		dxf = read_dxf(path)
	except DxfReadError as error:
		return None, [Flag("DXF_UNREADABLE", "warn", f"DXF ignored: {error}")]
	if dxf.is_flat_pattern:
		return dxf, []
	return dxf, [Flag("DXF_NOT_FLAT", "info", f"DXF not used: {dxf.reason}")]


def flag_duplicate_groups(analyses: dict[str, AssemblyAnalysis]) -> list[Flag]:
	"""One warning per group of geometrically identical parts across the request."""
	hashes = {
		part.part_number: part.geometry_hash
		for analysis in analyses.values()
		for part in analysis.parts
		if part.geometry_hash
	}
	return [
		Flag(
			"DUPLICATE_SHARED_SETUP",
			"warn",
			f"geometrically identical to {', '.join(others)}; confirm not mirror/hand before sharing setup",
			first,
		)
		for first, *others in find_duplicate_groups(hashes)
	]


def get_pricing_request(
	analyses: dict[str, AssemblyAnalysis], weld_overrides: dict[str, float] | None = None
) -> AssemblyRequest:
	"""Parts and weld length per assembly; refuses any assembly with an error flag."""
	weld_overrides = weld_overrides or {}
	unknown = sorted(set(weld_overrides) - set(analyses))
	if unknown:
		raise ValueError(f"weld override for unknown assemblies: {', '.join(unknown)}")
	request = {}
	for name, analysis in analyses.items():
		if analysis.has_errors:
			codes = ", ".join(sorted({flag.code for flag in analysis.error_flags}))
			raise ValueError(f"{name}: refused to price; error flags: {codes}")
		weld_mm = weld_overrides.get(name, analysis.weld_length.value)
		if not math.isfinite(weld_mm):
			raise ValueError(f"{name}: weld length must be finite, got {weld_mm}")
		request[name] = (analysis.parts, weld_mm)
	return request


def price_analyses(
	analyses: dict[str, AssemblyAnalysis],
	card: RateCard,
	quantity: int = 1,
	weld_overrides: dict[str, float] | None = None,
) -> dict[str, AssemblyPrice]:
	"""Price analysed assemblies as one request; weld length is the override if given, else the estimate.

	Setup is shared between parts with equal geometry_hash; callers must also call
	flag_duplicate_groups(analyses) to surface DUPLICATE_SHARED_SETUP for review.
	"""
	return price_request(get_pricing_request(analyses, weld_overrides), card, quantity)
