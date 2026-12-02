from collections import Counter
from typing import TYPE_CHECKING

from cad_quote.engine.models import AssemblyPrice, Flag

if TYPE_CHECKING:
	from cad_quote.engine.accuracy import AccuracyReport, AssemblyAccuracy, Comparison, PartAccuracy

PART_COLUMNS = ("thickness", "net weight", "bends", "pierces", "cut length", "blank area")


def _number(value: float) -> str:
	return f"{value:g}" if abs(value) < 1000 else f"{value:,.0f}"


def _cell(metric: "Comparison") -> str:
	verdict = "" if metric.passed else " **FAIL**"
	error = "n/a" if metric.error_pct is None else f"{metric.error_pct:+.1f}%"
	return f"{_number(metric.derived)} / {_number(metric.workbook)} ({error}){verdict}"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
	lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
	return lines + ["| " + " | ".join(row) + " |" for row in rows]


def _flag_summary(flags: list[Flag]) -> str:
	counts = Counter(flag.code for flag in flags)
	return ", ".join(f"{code} x{count}" if count > 1 else code for code, count in sorted(counts.items()))


def render_parts(report: "AccuracyReport") -> list[str]:
	"""Derived vs workbook per part and metric."""
	tolerances = ", ".join(
		f"{name} {metric.tolerance.label}" for name, metric in report.parts[0].metrics.items()
	) if report.parts else ""
	rows = [
		[row.part_number, row.net_weight_source, *(_cell(row.metrics[name]) for name in PART_COLUMNS),
			"pass" if not row.failed_metrics else "FAIL"]
		for row in report.parts
	]
	header = ["Part", "Weight from", *PART_COLUMNS, "AC-7"]
	return ["## Parts", "", f"Cells are derived / workbook (error). Tolerances: {tolerances}.", "",
		*_table(header, rows), ""]


def _price_row(assembly: "AssemblyAccuracy", basis: str, weld_mm: float, price: AssemblyPrice) -> list[str]:
	return [
		assembly.drawing_number, basis, _number(weld_mm),
		f"{price.unit_price:,.2f} ({assembly.unit_delta_pct(price):+.1f}%)",
		f"{price.quoted_unit_price:,.0f} ({assembly.quoted_delta_pct(price):+.1f}%)",
	]


def render_assemblies(report: "AccuracyReport") -> list[str]:
	"""Unit and quoted price per weld basis, deltas vs the workbook."""
	rows = []
	for assembly in report.assemblies:
		workbook = assembly.workbook
		rows += [
			[assembly.drawing_number, "workbook", _number(workbook.weld_mm), f"{workbook.unit_price:,.2f}",
				f"{workbook.quoted_unit_price:,.0f}"],
			_price_row(assembly, "derived parts + workbook weld", workbook.weld_mm, assembly.with_workbook_weld),
			_price_row(assembly, "derived parts + estimated weld", assembly.estimated_weld_mm,
				assembly.with_estimated_weld),
		]
	flags = [f"- {assembly.name}: {_flag_summary(assembly.flags)}" for assembly in report.assemblies]
	header = ["Assembly", "Basis", "Weld mm", "Unit price ₹ (Δ)", "Quoted ₹ (Δ)"]
	return ["## Assemblies", "", "Each assembly priced alone at qty 1, as the workbook does.", "",
		*_table(header, rows), "", "Flags raised:", "", *flags, ""]


def render_tiers(report: "AccuracyReport") -> list[str]:
	"""Quoted unit price per quantity break, each assembly priced alone."""
	names = [assembly.name for assembly in report.assemblies]
	header = ["Qty", *(f"{name} {basis}" for name in names for basis in ("workbook weld", "estimated weld"))]
	rows = [
		[str(quantity), *(f"{price:,.0f}" for name in names for price in prices[name])]
		for quantity, prices in report.tiers.items()
	]
	return ["## Quantity breaks", "", "Quoted unit price ₹; setup spread over the batch.", "",
		*_table(header, rows), ""]


def get_findings(report: "AccuracyReport") -> list[str]:
	"""Short notes on failures, largest errors, weld and shared setup."""
	failures = [
		f"{row.part_number} {name}: {_cell(row.metrics[name])} outside {row.metrics[name].tolerance.label}"
		for row in report.parts for name in row.failed_metrics
	]
	passing = f"All {len(report.parts)} part rows pass the AC-7 tolerances." if report.parts else "No part rows derived."
	findings = failures or [passing]
	findings += [f"Not derived (no part input): {number}" for number in report.missing_parts]
	for name in ("cut length", "blank area") if report.parts else ():
		worst = max(report.parts, key=lambda row: abs(row.metrics[name].error_pct or 0))
		findings.append(f"Largest {name} error: {worst.part_number} {_cell(worst.metrics[name])}.")
	findings += [
		f"Net weight of {row.part_number} comes from STEP volume (no PDF part sheet)."
		for row in report.parts if row.net_weight_source == "STEP"
	]
	findings += [_weld_finding(assembly) for assembly in report.assemblies]
	return [*findings, _shared_setup_finding(report)]


def _weld_finding(assembly: "AssemblyAccuracy") -> str:
	workbook_weld = assembly.workbook.weld_mm
	weld_delta = (assembly.estimated_weld_mm - workbook_weld) / workbook_weld * 100
	quoted_delta = assembly.quoted_delta_pct(assembly.with_estimated_weld)
	return (
		f"{assembly.drawing_number}: estimated weld {assembly.estimated_weld_mm:g} mm vs workbook "
		f"{workbook_weld:g} mm ({weld_delta:+.0f}%) moves the quote {quoted_delta:+.1f}% "
		f"(owner decision, requirements §8 item 4)."
	)


def _shared_setup_finding(report: "AccuracyReport") -> str:
	workbook_total = sum(assembly.workbook.quoted_unit_price for assembly in report.assemblies)
	return (
		f"Pricing both assemblies in one request shares setup across {len(report.duplicate_flags)} duplicate "
		f"groups (workbook weld): total ₹{report.shared_setup_quoted_total:,.0f} vs workbook "
		f"₹{workbook_total:,.0f}; each pair raises DUPLICATE_SHARED_SETUP (confirm not mirror/hand)."
	)


def render_markdown(report: "AccuracyReport") -> str:
	"""The accuracy report as concise Markdown."""
	lines = [
		"# CA147 accuracy report", "",
		"Derived from the PDF + STEP pipeline, compared with the quote workbook; default rate card.", "",
		*render_parts(report), *render_assemblies(report), *render_tiers(report),
		"## Findings", "", *(f"- {finding}" for finding in get_findings(report)),
	]
	return "\n".join(lines) + "\n"
