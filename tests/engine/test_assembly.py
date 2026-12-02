import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from cad_quote.engine.assembly import estimate_weld_length, find_duplicate_groups, fingerprint
from cad_quote.engine.sheet_metal import analyze_sheet_metal
from cad_quote.engine.step_reader import solid_facts_from_shape
from tests.engine.shapes import box, cylinder, l_bracket


def _solid(shape, index=0):
	return solid_facts_from_shape(shape, index)


def _moved(shape, angle=0.7, shift=(10.0, 20.0, 30.0)):
	transform = gp_Trsf()
	transform.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(1, 1, 0)), angle)
	transform.SetTranslationPart(gp_Vec(*shift))
	return BRepBuilderAPI_Transform(shape, transform, True).Shape()


def test_duplicates_across_assemblies(ca147_solids):
	prints = {part: fingerprint(solid) for part, solid in ca147_solids.items()}
	assert find_duplicate_groups(prints) == [
		["CA147-180-030-005", "CA147-180-040-009"],
		["CA147-180-030-006", "CA147-180-040-008"],
	]
	assert prints["CA147-180-030-003"] != prints["CA147-180-040-003"]


def test_fingerprint_stable_under_rerun(ca147_solids):
	solid = ca147_solids["CA147-180-030-005"]
	assert fingerprint(solid) == fingerprint(solid)


def test_fingerprint_ignores_placement_and_rotation():
	original = box((0, 0, 0), (50, 30, 1.6))
	assert fingerprint(_solid(original)) == fingerprint(_solid(_moved(original)))


def test_fingerprint_is_blind_to_mirror_images_by_design():
	"""Known, flagged limit: mirror/hand parts hash equal; Task 8 raises DUPLICATE_SHARED_SETUP."""
	bracket = BRepAlgoAPI_Cut(l_bracket(), cylinder((-20, 8, -1), (0, 0, 1), 3, 5)).Shape()
	transform = gp_Trsf()
	transform.SetMirror(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 1, 0)))
	mirrored = BRepBuilderAPI_Transform(bracket, transform, True).Shape()
	assert fingerprint(_solid(bracket)) == fingerprint(_solid(mirrored))


def test_find_duplicate_groups_sorted_and_min_two():
	groups = find_duplicate_groups({"c": "x", "a": "x", "b": "y", "d": "z", "e": "z"})
	assert groups == [["a", "c"], ["d", "e"]]


def test_weld_synthetic():
	plate = _solid(box((0, 0, 0), (100, 100, 1.6)), 0)
	rib = _solid(box((30, 40, 1.6), (34, 1.6, 20)), 1)
	weld = estimate_weld_length({"A": plate, "B": rib}, {"A": 1.6, "B": 1.6})
	assert weld.value == pytest.approx(68.0, abs=0.5)
	assert weld.confidence == "estimated"


def test_no_contact_returns_zero_estimated():
	plate = _solid(box((0, 0, 0), (100, 100, 1.6)), 0)
	rib = _solid(box((30, 40, 5.0), (34, 1.6, 20)), 1)
	weld = estimate_weld_length({"A": plate, "B": rib}, {"A": 1.6, "B": 1.6})
	assert weld.value == 0.0
	assert weld.confidence == "estimated"


def test_point_contact_adds_nothing():
	first = _solid(box((0, 0, 0), (10, 10, 1.6)), 0)
	second = _solid(box((10, 10, 1.6), (10, 10, 1.6)), 1)
	assert estimate_weld_length({"A": first, "B": second}, {"A": 1.6, "B": 1.6}).value == 0.0


@pytest.mark.parametrize("assembly", ["031", "041"])
def test_weld_real_assemblies_positive_and_estimated(ca147_solids, ca147_features, assembly):
	prefix = f"CA147-180-0{assembly[1]}"
	parts = {part: solid for part, solid in ca147_solids.items() if part.startswith(prefix)}
	thickness = {part: ca147_features[part].thickness_mm.value for part in parts}
	weld = estimate_weld_length(parts, thickness)
	assert weld.value > 0
	assert weld.confidence == "estimated"
