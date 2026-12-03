import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from cad_quote.engine.sheet_metal import analyze_sheet_metal
from cad_quote.engine.step_reader import solid_facts_from_shape
from tests.engine.golden import PARTS, short_part_number
from tests.engine.shapes import box, cylinder, l_bracket, plate


def test_thickness(ca147_features):
	for part, result in ca147_features.items():
		golden = PARTS[short_part_number(part)]
		assert result.unsupported_reason is None, part
		assert result.thickness_mm.value == pytest.approx(golden.thickness, abs=0.01), part


def test_bends(ca147_features):
	for part, result in ca147_features.items():
		short = short_part_number(part)
		expected = {4, 5} if short == "040-003" else {PARTS[short].bends}
		assert result.bends.value in expected, part


def test_pierces(ca147_features):
	for part, result in ca147_features.items():
		assert result.pierces.value == PARTS[short_part_number(part)].pierces, part


def test_thick_block_unsupported():
	block = solid_facts_from_shape(BRepPrimAPI_MakeBox(20.0, 30.0, 40.0).Shape())
	result = analyze_sheet_metal(block)
	assert result.unsupported_reason
	assert result.thickness_mm is None
	assert result.bends is None
	assert result.pierces is None


def test_flat_plate_with_hole():
	part = BRepAlgoAPI_Cut(
		plate(),
		BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(50.0, 40.0, -1.0), gp_Dir(0, 0, 1)), 5.0, 4.0).Shape(),
	).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(part))
	assert result.unsupported_reason is None
	assert result.thickness_mm.value == pytest.approx(2.0, abs=0.01)
	assert result.bends.value == 0
	assert result.pierces.value == 2


def test_plate_with_boss_unsupported():
	part = BRepAlgoAPI_Fuse(plate(), box((40.0, 30.0, 2.0), (10.0, 10.0, 20.0))).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(part))
	assert "thickness is not constant" in result.unsupported_reason
	assert result.thickness_mm is None


def test_blind_pocket_unsupported():
	part = BRepAlgoAPI_Cut(plate(), box((40.0, 30.0, 1.0), (10.0, 10.0, 5.0))).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(part))
	assert "through-cuts" in result.unsupported_reason
	assert result.pierces is None


def test_l_bracket_hole_in_base():
	part = BRepAlgoAPI_Cut(l_bracket(), cylinder((-20, 15, -1), (0, 0, 1), 1.5, 4)).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(part))
	assert result.unsupported_reason is None
	assert result.thickness_mm.value == pytest.approx(1.6, abs=0.01)
	assert result.bends.value == 1
	assert result.pierces.value == 2


def test_l_bracket_hole_through_bend_unsupported():
	hole = cylinder((-1.0, 15, 4.6), (1, 0, -1), 1.5, 8)
	part = BRepAlgoAPI_Cut(l_bracket(), hole).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(part))
	assert "crosses a bend" in result.unsupported_reason
	assert result.thickness_mm is None
	assert result.bends is None
	assert result.pierces is None


def test_confidence_is_measured_for_counts(ca147_features):
	for part, result in ca147_features.items():
		for derived in (result.thickness_mm, result.bends, result.pierces):
			assert derived.confidence == "measured", part
			assert derived.source, part


def test_l_bracket_cut_out_across_bend_tangent_unsupported():
	part = BRepAlgoAPI_Cut(l_bracket(), box((-3, 10, -1), (5, 6, 6))).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(part))
	assert "crosses a bend" in result.unsupported_reason
	assert result.pierces is None
