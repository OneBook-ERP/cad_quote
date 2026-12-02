import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

from cad_quote.engine.step_reader import (
	StepReadError,
	match_solids_to_bom,
	read_step,
	solid_facts_from_shape,
)

WEIGHTS_031 = {"030-003": 420.16, "030-005": 45.94, "030-006": 43.38}


def test_031_solids(step_path):
	solids = read_step(step_path("031"))
	assert len(solids) == 3
	volumes = sorted((s.volume_mm3 for s in solids), reverse=True)
	assert volumes == pytest.approx([52520.6, 5741.9, 5422.0], abs=0.2)
	biggest = max(solids, key=lambda s: s.volume_mm3)
	assert biggest.area_mm2 == pytest.approx(67116.4, abs=0.5)


def test_041_solids(step_path):
	solids = read_step(step_path("041"))
	assert len(solids) == 4
	assert min(s.volume_mm3 for s in solids) == pytest.approx(2006.2, abs=0.2)


def test_match_031(step_path):
	solids = read_step(step_path("031"))
	result = match_solids_to_bom(solids, dict(WEIGHTS_031))
	assert set(result.matched) == set(WEIGHTS_031)
	assert result.unmatched_solids == []
	assert result.unmatched_parts == []
	assert result.by_elimination == []


def test_unmatched_flagged(step_path):
	solids = read_step(step_path("031"))
	weights = {"030-003": 420.16, "030-005": 45.94, "999": 1000.0}
	result = match_solids_to_bom(solids, weights)
	assert result.unmatched_parts == ["999"]
	assert len(result.unmatched_solids) == 1
	leftover = solids[result.unmatched_solids[0]]
	assert leftover.volume_mm3 == pytest.approx(5422.0, abs=0.2)


def test_match_by_elimination(step_path):
	solids = read_step(step_path("031"))
	weights = {"030-003": 420.16, "030-005": 45.94, "030-006": None}
	result = match_solids_to_bom(solids, weights)
	assert set(result.matched) == set(weights)
	assert result.by_elimination == ["030-006"]


def test_ambiguous_unknown_weights_stay_unmatched(step_path):
	solids = read_step(step_path("031"))
	weights = {"030-003": 420.16, "A": None, "B": None}
	result = match_solids_to_bom(solids, weights)
	assert list(result.matched) == ["030-003"]
	assert result.unmatched_parts == ["A", "B"]
	assert len(result.unmatched_solids) == 2


def test_missing_file_raises(tmp_path):
	with pytest.raises(StepReadError):
		read_step(tmp_path / "nope.step")


def test_garbage_file_raises(tmp_path):
	path = tmp_path / "junk.step"
	path.write_bytes(bytes(range(256)) * 8)
	with pytest.raises(StepReadError):
		read_step(path)


def test_solid_facts_from_shape():
	shape = BRepPrimAPI_MakeBox(10, 20, 30).Shape()
	facts = solid_facts_from_shape(shape)
	assert facts.volume_mm3 == pytest.approx(6000, abs=0.01)
	assert facts.bbox_mm == pytest.approx((30, 20, 10))
	assert facts.planar_faces == 6
