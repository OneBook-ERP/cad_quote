import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from cad_quote.engine.drawing_pdf import parse_drawing_pdf
from cad_quote.engine.sheet_metal import analyze_sheet_metal
from cad_quote.engine.step_reader import match_solids_to_bom, read_step, solid_facts_from_shape
from tests.engine.conftest import FIXTURES_DIR
from tests.engine.golden import PARTS, short_part_number

ASSEMBLIES = ("031", "041")


def _matched_solids(assembly: str) -> dict:
	facts = parse_drawing_pdf(FIXTURES_DIR / f"CA147-180-{assembly}-000B.PDF")
	weights = {
		row.part_number: facts.part_sheets[row.part_number].net_weight_g
		if row.part_number in facts.part_sheets
		else None
		for row in facts.bom
	}
	result = match_solids_to_bom(read_step(FIXTURES_DIR / f"CA147-180-{assembly}-000B.STEP"), weights)
	assert result.unmatched_parts == [], result
	return result.matched


@pytest.fixture(scope="module")
def features() -> dict:
	"""Sheet features of every CA147 child part, keyed by full part number."""
	solids = {}
	for assembly in ASSEMBLIES:
		solids.update(_matched_solids(assembly))
	assert {short_part_number(part) for part in solids} == set(PARTS)
	return {part: analyze_sheet_metal(solid) for part, solid in solids.items()}


def test_thickness(features):
	for part, result in features.items():
		golden = PARTS[short_part_number(part)]
		assert result.unsupported_reason is None, part
		assert result.thickness_mm.value == pytest.approx(golden.thickness, abs=0.01), part


def test_bends(features):
	for part, result in features.items():
		short = short_part_number(part)
		expected = {4, 5} if short == "040-003" else {PARTS[short].bends}
		assert result.bends.value in expected, part


def test_pierces(features):
	for part, result in features.items():
		assert result.pierces.value == PARTS[short_part_number(part)].pierces, part


def test_thick_block_unsupported():
	block = solid_facts_from_shape(BRepPrimAPI_MakeBox(20.0, 30.0, 40.0).Shape())
	result = analyze_sheet_metal(block)
	assert result.unsupported_reason
	assert result.thickness_mm is None
	assert result.bends is None
	assert result.pierces is None


def _plate():
	return BRepPrimAPI_MakeBox(100.0, 80.0, 2.0).Shape()


def _box(corner: tuple[float, float, float], size: tuple[float, float, float]):
	return BRepPrimAPI_MakeBox(gp_Pnt(*corner), *size).Shape()


def test_flat_plate_with_hole():
	plate = BRepAlgoAPI_Cut(
		_plate(),
		BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(50.0, 40.0, -1.0), gp_Dir(0, 0, 1)), 5.0, 4.0).Shape(),
	).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(plate))
	assert result.unsupported_reason is None
	assert result.thickness_mm.value == pytest.approx(2.0, abs=0.01)
	assert result.bends.value == 0
	assert result.pierces.value == 2


def test_plate_with_boss_unsupported():
	part = BRepAlgoAPI_Fuse(_plate(), _box((40.0, 30.0, 2.0), (10.0, 10.0, 20.0))).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(part))
	assert "thickness is not constant" in result.unsupported_reason
	assert result.thickness_mm is None


def test_blind_pocket_unsupported():
	part = BRepAlgoAPI_Cut(_plate(), _box((40.0, 30.0, 1.0), (10.0, 10.0, 5.0))).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(part))
	assert "through-cuts" in result.unsupported_reason
	assert result.pierces is None


def _cylinder(origin: tuple[float, float, float], direction: tuple[float, float, float], radius, height):
	return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*origin), gp_Dir(*direction)), radius, height).Shape()


def _l_bracket():
	"""L-bracket, t=1.6, inner bend radius 2, bend axis along Y through (0, y, 3.6)."""
	ring = BRepAlgoAPI_Cut(
		_cylinder((0, 0, 3.6), (0, 1, 0), 3.6, 30), _cylinder((0, 0, 3.6), (0, 1, 0), 2.0, 30)
	)
	bend = BRepAlgoAPI_Common(ring.Shape(), _box((0, 0, 0), (3.6, 30, 3.6))).Shape()
	base = BRepAlgoAPI_Fuse(_box((-40, 0, 0), (40, 30, 1.6)), bend).Shape()
	return BRepAlgoAPI_Fuse(base, _box((2.0, 0, 3.6), (1.6, 30, 40))).Shape()


def test_l_bracket_hole_in_base():
	part = BRepAlgoAPI_Cut(_l_bracket(), _cylinder((-20, 15, -1), (0, 0, 1), 1.5, 4)).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(part))
	assert result.unsupported_reason is None
	assert result.thickness_mm.value == pytest.approx(1.6, abs=0.01)
	assert result.bends.value == 1
	assert result.pierces.value == 2


def test_l_bracket_hole_through_bend_unsupported():
	hole = _cylinder((-1.0, 15, 4.6), (1, 0, -1), 1.5, 8)
	part = BRepAlgoAPI_Cut(_l_bracket(), hole).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(part))
	assert "crosses a bend" in result.unsupported_reason
	assert result.thickness_mm is None
	assert result.bends is None
	assert result.pierces is None


def test_confidence_is_measured_for_counts(features):
	for part, result in features.items():
		for derived in (result.thickness_mm, result.bends, result.pierces):
			assert derived.confidence == "measured", part
			assert derived.source, part


def test_l_bracket_cut_out_across_bend_tangent_unsupported():
	part = BRepAlgoAPI_Cut(_l_bracket(), _box((-3, 10, -1), (5, 6, 6))).Shape()
	result = analyze_sheet_metal(solid_facts_from_shape(part))
	assert "crosses a bend" in result.unsupported_reason
	assert result.pierces is None
