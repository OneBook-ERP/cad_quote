import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from cad_quote.engine.accuracy_markdown import render_markdown
from cad_quote.engine.costing import price_tiers
from cad_quote.engine.models import AssemblyAnalysis, AssemblyPrice, Flag, PartInput, RateCard
from cad_quote.engine.pipeline import (
	analyze_assembly,
	flag_duplicate_groups,
	get_pricing_request,
	group_by_assembly,
	price_analyses,
)
from cad_quote.engine.workbook import Workbook, WorkbookAssembly, WorkbookPart, find_workbook, read_workbook

TIER_QUANTITIES = (1, 5, 10, 25, 50)


@dataclass(frozen=True)
class Tolerance:
	"""AC-7 bound: absolute difference, or a fraction of the workbook value."""

	kind: Literal["absolute", "relative"]
	limit: float

	@property
	def label(self) -> str:
		if self.kind == "relative":
			return f"±{self.limit:.0%}"
		return "exact" if self.limit == 0 else f"±{self.limit}"


Metric = tuple[Callable[[PartInput], float], Callable[[WorkbookPart], float], Tolerance]
METRICS: dict[str, Metric] = {
	"thickness": (lambda part: part.thickness_mm, lambda row: row.thickness_mm, Tolerance("absolute", 0)),
	"net weight": (lambda part: part.net_weight_g, lambda row: row.net_weight_g, Tolerance("relative", 0.01)),
	"bends": (lambda part: part.bends, lambda row: row.bends, Tolerance("absolute", 0)),
	"pierces": (lambda part: part.pierces, lambda row: row.pierces, Tolerance("absolute", 0)),
	"cut length": (lambda part: part.cut_length_mm, lambda row: row.cut_length_mm, Tolerance("relative", 0.10)),
	"blank area": (
		lambda part: part.blank_length_mm * part.blank_width_mm,
		lambda row: row.blank_area_mm2,
		Tolerance("relative", 0.10),
	),
}


@dataclass(frozen=True)
class Comparison:
	derived: float
	workbook: float
	tolerance: Tolerance

	@property
	def error_pct(self) -> float | None:
		"""Signed error in percent of the workbook value; None when the workbook value is zero."""
		if self.workbook == 0:
			return None
		return (self.derived - self.workbook) / self.workbook * 100

	@property
	def passed(self) -> bool:
		allowed = self.tolerance.limit * (abs(self.workbook) if self.tolerance.kind == "relative" else 1)
		return abs(self.derived - self.workbook) <= allowed


@dataclass(frozen=True)
class PartAccuracy:
	part_number: str
	net_weight_source: str
	metrics: dict[str, Comparison]

	@property
	def failed_metrics(self) -> list[str]:
		return [name for name, metric in self.metrics.items() if not metric.passed]


@dataclass(frozen=True)
class AssemblyAccuracy:
	"""Derived-input prices with the workbook weld and with the estimated weld, priced alone."""

	name: str
	drawing_number: str
	workbook: WorkbookAssembly
	estimated_weld_mm: float
	with_workbook_weld: AssemblyPrice
	with_estimated_weld: AssemblyPrice
	flags: list[Flag]

	def unit_delta_pct(self, price: AssemblyPrice) -> float:
		return (price.unit_price - self.workbook.unit_price) / self.workbook.unit_price * 100

	def quoted_delta_pct(self, price: AssemblyPrice) -> float:
		return (price.quoted_unit_price - self.workbook.quoted_unit_price) / self.workbook.quoted_unit_price * 100


@dataclass(frozen=True)
class AccuracyReport:
	parts: list[PartAccuracy]
	missing_parts: list[str]
	assemblies: list[AssemblyAccuracy]
	tiers: dict[int, dict[str, tuple[float, float]]]
	shared_setup_quoted_total: float
	duplicate_flags: list[Flag]


def get_part_accuracy(part: PartInput, row: WorkbookPart, flags: list[Flag]) -> PartAccuracy:
	"""Compare one derived part with its workbook row."""
	from_step = any(flag.code == "WEIGHT_FROM_STEP" and flag.part_number == part.part_number for flag in flags)
	metrics = {
		name: Comparison(derived(part), workbook(row), tolerance)
		for name, (derived, workbook, tolerance) in METRICS.items()
	}
	return PartAccuracy(part.part_number, "STEP" if from_step else "PDF", metrics)


def get_assembly_accuracy(
	name: str, analysis: AssemblyAnalysis, workbook: WorkbookAssembly, card: RateCard
) -> AssemblyAccuracy:
	"""Price one assembly alone, as the workbook does, with the workbook and the estimated weld."""
	alone = {name: analysis}
	with_workbook_weld = price_analyses(alone, card, weld_overrides={name: workbook.weld_mm})[name]
	with_estimated_weld = price_analyses(alone, card)[name]
	return AssemblyAccuracy(
		name, analysis.drawing.drawing_number, workbook, analysis.weld_length.value,
		with_workbook_weld, with_estimated_weld, analysis.flags,
	)


def get_tiers(
	analyses: dict[str, AssemblyAnalysis], workbook: Workbook, card: RateCard
) -> dict[int, dict[str, tuple[float, float]]]:
	"""Quoted unit price per quantity break and assembly: (workbook weld, estimated weld), each priced alone."""
	tiers: dict[int, dict[str, tuple[float, float]]] = {quantity: {} for quantity in TIER_QUANTITIES}
	for name, analysis in analyses.items():
		weld_mm = workbook.assemblies[analysis.drawing.drawing_number].weld_mm
		fixed = price_tiers(get_pricing_request({name: analysis}, {name: weld_mm}), card, TIER_QUANTITIES)
		estimated = price_tiers(get_pricing_request({name: analysis}), card, TIER_QUANTITIES)
		for quantity in TIER_QUANTITIES:
			prices = (fixed[quantity][name].quoted_unit_price, estimated[quantity][name].quoted_unit_price)
			tiers[quantity][name] = prices
	return tiers


def build_accuracy_report(fixtures_dir: Path, card: RateCard | None = None) -> AccuracyReport:
	"""Compare pipeline output for every assembly in a folder with its quote workbook."""
	card = card or RateCard()
	workbook = read_workbook(find_workbook(fixtures_dir))
	groups = group_by_assembly(Path(fixtures_dir).iterdir())
	analyses = {name: analyze_assembly(files, card) for name, files in groups.items()}
	derived = {part.part_number: (part, analysis) for analysis in analyses.values() for part in analysis.parts}
	parts = [
		get_part_accuracy(derived[number][0], row, derived[number][1].flags)
		for number, row in workbook.parts.items()
		if number in derived
	]
	assemblies = [
		get_assembly_accuracy(name, analysis, workbook.assemblies[analysis.drawing.drawing_number], card)
		for name, analysis in analyses.items()
	]
	welds = {name: workbook.assemblies[analysis.drawing.drawing_number].weld_mm for name, analysis in analyses.items()}
	shared = price_analyses(analyses, card, weld_overrides=welds)
	return AccuracyReport(
		parts,
		[number for number in workbook.parts if number not in derived],
		assemblies,
		get_tiers(analyses, workbook, card),
		sum(price.quoted_unit_price for price in shared.values()),
		flag_duplicate_groups(analyses),
	)


def main(argv: list[str] | None = None) -> None:
	"""CLI: python -m cad_quote.engine.accuracy <fixtures_dir> <output.md>."""
	arguments = sys.argv[1:] if argv is None else argv
	if len(arguments) != 2:
		raise SystemExit("usage: python -m cad_quote.engine.accuracy <fixtures_dir> <output.md>")
	fixtures_dir, output = [Path(argument) for argument in arguments]
	output.write_text(render_markdown(build_accuracy_report(fixtures_dir)))


if __name__ == "__main__":
	main()
