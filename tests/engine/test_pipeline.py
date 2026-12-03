import math
import random
import time
from dataclasses import replace

import pytest

from cad_quote.engine import pipeline
from cad_quote.engine.drawing_pdf import parse_drawing_pdf
from cad_quote.engine.models import AssemblyFiles, BomRow, Derived, DrawingFacts, PartSheet, RateCard
from cad_quote.engine.pipeline import (
	analyze_assembly,
	analyze_parts,
	flag_duplicate_groups,
	group_by_assembly,
	price_analyses,
)
from cad_quote.engine.step_reader import solid_facts_from_shape
from tests.engine.golden import ASSEMBLIES
from tests.engine.shapes import box, l_bracket

CARD = RateCard()
OK_CHUTE = "CA147-180-041-000B"
REJECTION_CHUTE = "CA147-180-031-000B"
SHORT_NAMES = {OK_CHUTE: "041", REJECTION_CHUTE: "031"}
DUPLICATE_PARTS = ("030-005", "040-009", "030-006", "040-008")


def _codes(flags, part_number=None):
	return {flag.code for flag in flags if part_number is None or flag.part_number == part_number}


def _weights(analysis):
	return {part.part_number: part.net_weight_g for part in analysis.parts}


def _synthetic_drawing(weight_g, quantity=1, material="SS304"):
	part_number = "TEST-001"
	row = BomRow(1, part_number, "A", "test part", "MAKE", material, "", 1.6, 30, 80, quantity)
	sheets = {} if weight_g is None else {part_number: PartSheet(part_number, weight_g, None, None)}
	return DrawingFacts("TEST-000", "A", "test assembly", weight_g, bom=[row], part_sheets=sheets)


def _synthetic_analysis(shape, card=CARD, quantity=1, material="SS304", copies=1):
	solids = [solid_facts_from_shape(shape, index) for index in range(copies)]
	drawing = _synthetic_drawing(solids[0].volume_mm3 * 8.0 / 1000, quantity, material)
	return analyze_parts(drawing, solids, card)


def _error_codes(analysis):
	return {(flag.code, flag.part_number) for flag in analysis.flags if flag.severity == "error"}


def test_group_by_assembly(fixtures_dir):
	paths = [fixtures_dir / f"{name}.{extension}" for name in SHORT_NAMES for extension in ("PDF", "STEP", "dxf")]
	random.Random(7).shuffle(paths)
	groups = group_by_assembly([*paths, fixtures_dir / "costing.xlsx"])
	assert set(groups) == set(SHORT_NAMES)
	for name, files in groups.items():
		assert files == AssemblyFiles(
			name, fixtures_dir / f"{name}.PDF", fixtures_dir / f"{name}.STEP", fixtures_dir / f"{name}.dxf"
		)


def test_group_by_assembly_rejects_two_files_of_one_kind(tmp_path):
	with pytest.raises(ValueError, match="A-000B"):
		group_by_assembly([tmp_path / "A-000B.STEP", tmp_path / "A-000B.stp"])


def test_analyze_041_and_031(ca147_analyses):
	ok_chute, rejection_chute = ca147_analyses[OK_CHUTE], ca147_analyses[REJECTION_CHUTE]
	assert _weights(ok_chute) == {
		"CA147-180-040-003": 498.19,
		"CA147-180-040-009": 45.94,
		"CA147-180-040-008": 43.38,
		"CA147-180-040-007": 16.05,
	}
	weights = _weights(rejection_chute)
	assert len(weights) == 3
	assert weights["CA147-180-030-003"] == 420.16
	assert weights["CA147-180-030-005"] == 45.94
	assert weights["CA147-180-030-006"] == pytest.approx(43.38, abs=0.5)
	assert {"WEIGHT_FROM_STEP", "MATCHED_BY_ELIMINATION"} <= _codes(rejection_chute.flags, "CA147-180-030-006")
	for analysis in (ok_chute, rejection_chute):
		codes = _codes(analysis.flags)
		assert "WELD_ESTIMATED" in codes
		assert not codes & {"UNSUPPORTED_GEOMETRY", "UNMATCHED_SOLID", "UNMATCHED_PART"}
		assert not analysis.has_errors, analysis.flags
		assert analysis.duplicate_groups == []
		assert all(part.geometry_hash for part in analysis.parts)
		assert "DXF_NOT_FLAT" in codes


def test_duplicate_group_raises_shared_setup_flag(ca147_analyses):
	flags = flag_duplicate_groups(ca147_analyses)
	assert {flag.code for flag in flags} == {"DUPLICATE_SHARED_SETUP"}
	assert {flag.severity for flag in flags} == {"warn"}
	named = sorted(
		sorted(part for part in DUPLICATE_PARTS if part in f"{flag.part_number} {flag.message}") for flag in flags
	)
	assert named == [["030-005", "040-009"], ["030-006", "040-008"]]
	assert all("mirror/hand" in flag.message for flag in flags)


def test_missing_step_flagged(pdf_path):
	analysis = analyze_assembly(AssemblyFiles(OK_CHUTE, pdf_path("041"), None, None))
	assert analysis.parts == []
	assert [(flag.code, flag.severity) for flag in analysis.flags] == [("MISSING_STEP", "error")]
	assert analysis.weld_length is None


def test_missing_pdf_raises(step_path):
	with pytest.raises(ValueError, match="no drawing PDF"):
		analyze_assembly(AssemblyFiles(OK_CHUTE, None, step_path("041"), None))


def test_unsupported_part_gets_flag_and_no_part_input():
	analysis = _synthetic_analysis(box((0, 0, 0), (50, 40, 20)))
	assert analysis.parts == []
	assert ("UNSUPPORTED_GEOMETRY", "error", "TEST-001") in {
		(flag.code, flag.severity, flag.part_number) for flag in analysis.flags
	}
	assert analysis.has_errors


def test_assembly_with_error_flag_is_refused():
	analysis = _synthetic_analysis(box((0, 0, 0), (50, 40, 20)))
	with pytest.raises(ValueError, match=r"TEST-000.*UNSUPPORTED_GEOMETRY"):
		price_analyses({"TEST-000": analysis}, CARD)


def test_supported_synthetic_part_is_priceable():
	analysis = _synthetic_analysis(l_bracket())
	assert [part.part_number for part in analysis.parts] == ["TEST-001"]
	assert not analysis.has_errors, analysis.flags
	assert price_analyses({"TEST-000": analysis}, CARD)["TEST-000"].quoted_unit_price > 0


def test_net_weight_above_blank_is_cost_input_invalid():
	analysis = _synthetic_analysis(l_bracket(), replace(CARD, density_g_cc=1.0, blank_margin_mm=0.0))
	assert analysis.parts == []
	assert ("COST_INPUT_INVALID", "error", "TEST-001") in {
		(flag.code, flag.severity, flag.part_number) for flag in analysis.flags
	}


def test_non_finite_feature_is_flagged(monkeypatch):
	analyze = pipeline.analyze_sheet_metal

	def with_nan_cut(solid):
		return replace(analyze(solid), cut_length_mm=Derived(math.nan, "estimated", "test"))

	monkeypatch.setattr(pipeline, "analyze_sheet_metal", with_nan_cut)
	analysis = _synthetic_analysis(l_bracket())
	assert analysis.parts == []
	assert "NON_FINITE_VALUE" in _codes(analysis.flags, "TEST-001")
	assert analysis.has_errors


def _price_alone(analyses, name, weld_overrides=None):
	return price_analyses({name: analyses[name]}, CARD, weld_overrides=weld_overrides)[name]


def test_prices_within_5_percent_with_workbook_weld(ca147_analyses):
	for name, short in SHORT_NAMES.items():
		expected = ASSEMBLIES[short]
		price = _price_alone(ca147_analyses, name, {name: expected["weld_mm"]})
		assert price.quoted_unit_price == pytest.approx(expected["quoted"], rel=0.05), name


def test_prices_with_estimated_weld_are_reported_not_asserted(ca147_analyses):
	for name in SHORT_NAMES:
		analysis = ca147_analyses[name]
		assert "WELD_ESTIMATED" in _codes(analysis.flags)
		price = _price_alone(ca147_analyses, name)
		assert price.weld == pytest.approx(analysis.weld_length.value * CARD.weld_rate_per_mm)
		assert math.isfinite(price.unit_price)


def test_parse_time_under_60_seconds(pdf_path, step_path, dxf_path):
	parse_drawing_pdf(pdf_path("031"))
	started = time.perf_counter()
	analyze_assembly(AssemblyFiles(OK_CHUTE, pdf_path("041"), step_path("041"), dxf_path("041")))
	assert time.perf_counter() - started < 60


def test_bom_quantity_above_one_is_refused():
	analysis = _synthetic_analysis(l_bracket(), quantity=2)
	assert analysis.parts == []
	assert ("UNSUPPORTED_BOM_QUANTITY", "TEST-001") in _error_codes(analysis)
	assert "BOM quantity 2 not supported in v1" in " ".join(flag.message for flag in analysis.flags)
	with pytest.raises(ValueError, match="UNSUPPORTED_BOM_QUANTITY"):
		price_analyses({"TEST-000": analysis}, CARD)


def test_bom_quantity_with_second_solid_names_the_quantity():
	analysis = _synthetic_analysis(l_bracket(), quantity=2, copies=2)
	assert ("UNSUPPORTED_BOM_QUANTITY", "TEST-001") in _error_codes(analysis)
	extra = [flag for flag in analysis.flags if flag.code == "UNMATCHED_SOLID"]
	assert all("quantity > 1" in flag.message for flag in extra)


def test_material_other_than_rate_card_is_refused():
	analysis = _synthetic_analysis(l_bracket(), material="MS")
	assert analysis.parts == []
	assert ("UNSUPPORTED_MATERIAL", "TEST-001") in _error_codes(analysis)
	assert [part.part_number for part in _synthetic_analysis(l_bracket(), material="ss 304").parts] == ["TEST-001"]


def test_corrupt_dxf_is_flagged_and_analysis_continues(tmp_path, pdf_path, step_path):
	corrupt = tmp_path / f"{OK_CHUTE}.DXF"
	corrupt.write_text("not a dxf")
	analysis = analyze_assembly(AssemblyFiles(OK_CHUTE, pdf_path("041"), step_path("041"), corrupt))
	assert analysis.dxf is None
	assert ("DXF_UNREADABLE", "warn") in {(flag.code, flag.severity) for flag in analysis.flags}
	assert len(analysis.parts) == 4 and not analysis.has_errors


def test_non_finite_volume_matched_by_elimination_is_flagged():
	solid = replace(solid_facts_from_shape(l_bracket()), volume_mm3=math.nan)
	analysis = analyze_parts(_synthetic_drawing(None), [solid], CARD)
	assert analysis.parts == []
	assert ("NON_FINITE_VALUE", "TEST-001") in _error_codes(analysis)
