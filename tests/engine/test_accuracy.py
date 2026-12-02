import math

import pytest

from cad_quote.engine.accuracy import (
	METRICS,
	TIER_QUANTITIES,
	AccuracyReport,
	Comparison,
	Tolerance,
	build_accuracy_report,
	main,
)
from cad_quote.engine.accuracy_markdown import get_findings, render_markdown
from cad_quote.engine.workbook import find_workbook, read_workbook
from tests.engine.conftest import FIXTURES_DIR
from tests.engine.golden import ASSEMBLIES, PARTS, short_part_number

METRIC_NAMES = {"thickness", "net weight", "bends", "pierces", "cut length", "blank area"}


@pytest.fixture(scope="module")
def report():
	return build_accuracy_report(FIXTURES_DIR)


def test_read_workbook(fixtures_dir):
	workbook = read_workbook(find_workbook(fixtures_dir))
	assert {short_part_number(part) for part in workbook.parts} == set(PARTS)
	for part_number, part in workbook.parts.items():
		golden = PARTS[short_part_number(part_number)]
		assert (part.thickness_mm, part.net_weight_g, part.bends) == (golden.thickness, golden.net_weight_g, golden.bends)
		assert part.blank_area_mm2 == pytest.approx(golden.flat_length * golden.flat_width)
	for short, expected in ASSEMBLIES.items():
		assembly = workbook.assemblies[f"CA147-180-{short}-000"]
		assert assembly.weld_mm == expected["weld_mm"]
		assert assembly.quoted_unit_price == expected["quoted"]


def test_find_workbook_requires_exactly_one(tmp_path):
	with pytest.raises(ValueError, match="exactly one"):
		find_workbook(tmp_path)


def test_compare_tolerances():
	relative = Tolerance("relative", 0.10)
	assert Comparison(110.0, 100.0, relative).passed
	assert not Comparison(110.5, 100.0, relative).passed
	assert Comparison(110.0, 100.0, relative).error_pct == pytest.approx(10.0)
	exact = Tolerance("absolute", 0)
	assert Comparison(4, 4, exact).passed
	assert not Comparison(5, 4, exact).passed


def test_accuracy_report_covers_ac7(report):
	assert {short_part_number(row.part_number) for row in report.parts} == set(PARTS)
	assert report.missing_parts == []
	assert set(METRICS) == METRIC_NAMES
	for row in report.parts:
		assert set(row.metrics) == METRIC_NAMES
		assert all(math.isfinite(metric.derived) and math.isfinite(metric.error_pct) for metric in row.metrics.values())
		assert row.metrics["thickness"].passed, row
		assert row.metrics["net weight"].passed, row
		assert not row.failed_metrics, row
	assert [assembly.drawing_number for assembly in report.assemblies] == ["CA147-180-031-000", "CA147-180-041-000"]
	for assembly in report.assemblies:
		assert "WELD_ESTIMATED" in {flag.code for flag in assembly.flags}
		assert math.isfinite(assembly.with_estimated_weld.unit_price)
		assert abs(assembly.quoted_delta_pct(assembly.with_workbook_weld)) <= 5
	assert set(report.tiers) == set(TIER_QUANTITIES)


def test_accuracy_cli_writes_markdown(fixtures_dir, tmp_path):
	output = tmp_path / "accuracy-report.md"
	main([str(fixtures_dir), str(output)])
	text = output.read_text()
	for heading in ("## Parts", "## Assemblies", "## Quantity breaks", "## Findings"):
		assert heading in text
	assert all(f"CA147-180-{short}" in text for short in PARTS)
	for short in ASSEMBLIES:
		assert f"CA147-180-{short}-000: estimated weld" in text


def test_zero_workbook_value_has_no_error_percent():
	metric = Comparison(0.0, 0.0, Tolerance("relative", 0.10))
	assert metric.error_pct is None
	assert metric.passed


def test_findings_without_parts():
	report = AccuracyReport([], ["CA147-X"], [], {}, 0.0, [])
	assert "Not derived (no part input): CA147-X" in get_findings(report)
	assert "## Findings" in render_markdown(report)
