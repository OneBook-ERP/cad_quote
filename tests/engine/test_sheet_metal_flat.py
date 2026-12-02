import math

import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from cad_quote.engine.sheet_faces import PlaneFace
from cad_quote.engine.sheet_flat import K_FACTOR, unfold_sheet
from cad_quote.engine.sheet_metal import analyze_sheet_metal
from cad_quote.engine.step_reader import solid_facts_from_shape
from tests.engine.golden import PARTS, short_part_number
from tests.engine.shapes import cylinder, l_bracket, plate

STEEL_DENSITY_G_PER_CC = 8.0
L_BRACKET_LENGTH = 40 + 40 + math.pi / 2 * (2.0 + K_FACTOR * 1.6)


def _flat_fields(result) -> tuple:
	return (result.cut_length_mm, result.flat_area_mm2, result.blank_length_mm, result.blank_width_mm)


def test_flat_area(ca147_features):
	for part, result in ca147_features.items():
		golden = PARTS[short_part_number(part)]
		expected = golden.net_weight_g / STEEL_DENSITY_G_PER_CC / golden.thickness * 1000
		assert result.flat_area_mm2.value == pytest.approx(expected, rel=0.03), part


def test_cut_length(ca147_features):
	for part, result in ca147_features.items():
		golden = PARTS[short_part_number(part)]
		assert result.cut_length_mm.value == pytest.approx(golden.cut_length_mm, rel=0.10), part


def test_blank_area(ca147_features):
	for part, result in ca147_features.items():
		golden = PARTS[short_part_number(part)]
		blank_area = result.blank_length_mm.value * result.blank_width_mm.value
		assert blank_area == pytest.approx(golden.flat_length * golden.flat_width, rel=0.10), part
		assert blank_area >= 0.98 * result.flat_area_mm2.value, part
		assert result.blank_length_mm.value >= result.blank_width_mm.value, part


def test_estimates_are_flagged_estimated(ca147_features):
	for part, result in ca147_features.items():
		for derived in _flat_fields(result):
			assert derived.confidence == "estimated", part
			assert derived.source, part


def test_flat_plate_with_hole():
	part = BRepAlgoAPI_Cut(plate(), cylinder((50.0, 40.0, -1.0), (0, 0, 1), 5.0, 4.0)).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(part))
	assert result.flat_area_mm2.value == pytest.approx(100 * 80 - math.pi * 25, rel=1e-4)
	assert result.cut_length_mm.value == pytest.approx(2 * (100 + 80) + 2 * math.pi * 5, rel=1e-4)
	assert result.blank_length_mm.value == pytest.approx(100, abs=0.01)
	assert result.blank_width_mm.value == pytest.approx(80, abs=0.01)


def test_l_bracket_develops_with_bend_allowance():
	result = analyze_sheet_metal(solid_facts_from_shape(l_bracket()))
	edge_length = 2 * 30 + 2 * (40 + 40 + math.pi / 2 * (2.0 + 1.6 / 2))
	assert result.cut_length_mm.value == pytest.approx(edge_length, rel=1e-4)
	assert result.blank_length_mm.value == pytest.approx(L_BRACKET_LENGTH, abs=0.01)
	assert result.blank_width_mm.value == pytest.approx(30, abs=0.01)


def test_blank_is_orientation_independent():
	transform = gp_Trsf()
	transform.SetRotation(gp_Ax1(gp_Pnt(3, -7, 11), gp_Dir(1, 2, 3)), 0.7)
	moved = gp_Trsf()
	moved.SetTranslation(gp_Vec(12.5, -40.0, 3.0))
	shape = BRepBuilderAPI_Transform(l_bracket(), moved.Multiplied(transform), True).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(shape))
	assert result.blank_length_mm.value == pytest.approx(L_BRACKET_LENGTH, abs=0.01)
	assert result.blank_width_mm.value == pytest.approx(30, abs=0.01)
	assert "aligned to a bend axis" in result.blank_length_mm.source


def test_chute_blank_is_aligned_to_bends(ca147_features):
	part = next(part for part in ca147_features if short_part_number(part) == "040-003")
	result = ca147_features[part]
	golden = PARTS["040-003"]
	blank_area = result.blank_length_mm.value * result.blank_width_mm.value
	assert blank_area == pytest.approx(golden.flat_length * golden.flat_width, rel=0.03)


def test_flat_plate_without_bends_uses_smallest_rectangle():
	turn = gp_Trsf()
	turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), math.radians(30))
	shape = BRepBuilderAPI_Transform(plate(), turn, True).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(shape))
	assert result.blank_length_mm.value == pytest.approx(100, abs=0.01)
	assert result.blank_width_mm.value == pytest.approx(80, abs=0.01)
	assert "no bends: smallest enclosing rectangle" in result.blank_length_mm.source


def test_unsupported_part_has_no_flat_estimates():
	result = analyze_sheet_metal(solid_facts_from_shape(BRepPrimAPI_MakeBox(20.0, 30.0, 40.0).Shape()))
	assert result.unsupported_reason
	assert _flat_fields(result) == (None, None, None, None)


def _square_face(normal, offset, corners) -> PlaneFace:
	return PlaneFace(normal, offset, 100.0, 0, outline=tuple(corners))


def test_faces_not_joined_by_a_bend_cannot_unfold():
	bottom = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)]
	side = [(20, 0, 0), (20, 10, 0), (20, 10, 10), (20, 0, 10)]
	faces = [
		_square_face((0, 0, -1), 0.0, bottom),
		_square_face((0, 0, 1), 1.0, [(x, y, 1) for x, y, _ in bottom]),
		_square_face((1, 0, 0), 21.0, [(21, y, z) for _, y, z in side]),
		_square_face((-1, 0, 0), -20.0, side),
	]
	assert unfold_sheet(faces, [], 1.0) is None
