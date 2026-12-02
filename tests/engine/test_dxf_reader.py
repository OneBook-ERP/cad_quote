import math

import ezdxf
import pytest

from cad_quote.engine.dxf_reader import DxfReadError, read_dxf

RECTANGLE = [(0, 0), (200, 0), (200, 100), (0, 100)]


def _new_doc():
	doc = ezdxf.new()
	doc.units = 4
	return doc


def _add_rectangle_lines(msp) -> None:
	for index, start in enumerate(RECTANGLE):
		msp.add_line(start, RECTANGLE[(index + 1) % 4])


def _save(doc, tmp_path):
	path = tmp_path / "part.dxf"
	doc.saveas(path)
	return path


def _flat_doc():
	doc = _new_doc()
	msp = doc.modelspace()
	_add_rectangle_lines(msp)
	msp.add_circle((50, 50), 5)
	msp.add_circle((150, 50), 5)
	return doc


@pytest.mark.parametrize("assembly", ["031", "041"])
def test_supplied_dxfs_are_not_flat(dxf_path, assembly):
	facts = read_dxf(dxf_path(assembly))
	assert facts.is_flat_pattern is False
	assert facts.cut_length_mm is None
	assert facts.pierces is None
	assert facts.bbox_mm is None
	assert facts.reason


def test_synthetic_flat_pattern(tmp_path):
	facts = read_dxf(_save(_flat_doc(), tmp_path))
	assert facts.is_flat_pattern
	assert facts.cut_length_mm.value == pytest.approx(600 + 2 * 2 * math.pi * 5, abs=0.1)
	assert facts.cut_length_mm.confidence == "measured"
	assert facts.pierces == 3
	assert facts.bbox_mm == pytest.approx((200, 100))


def test_dimension_or_text_entities_disqualify(tmp_path):
	doc = _flat_doc()
	doc.modelspace().add_mtext("NOTE", dxfattribs={"insert": (0, 0)})
	facts = read_dxf(_save(doc, tmp_path))
	assert not facts.is_flat_pattern
	assert facts.cut_length_mm is None
	assert "MTEXT" in facts.reason


def test_lwpolyline_rectangle(tmp_path):
	doc = _new_doc()
	doc.modelspace().add_lwpolyline(RECTANGLE, close=True)
	facts = read_dxf(_save(doc, tmp_path))
	assert facts.is_flat_pattern
	assert facts.cut_length_mm.value == pytest.approx(600)
	assert facts.pierces == 1
	assert facts.bbox_mm == pytest.approx((200, 100))


def test_rectangle_with_corner_arcs(tmp_path):
	doc = _new_doc()
	msp = doc.modelspace()
	msp.add_line((10, 0), (190, 0))
	msp.add_line((200, 10), (200, 90))
	msp.add_line((190, 100), (10, 100))
	msp.add_line((0, 90), (0, 10))
	msp.add_arc((190, 10), 10, 270, 360)
	msp.add_arc((190, 90), 10, 0, 90)
	msp.add_arc((10, 90), 10, 90, 180)
	msp.add_arc((10, 10), 10, 180, 270)
	facts = read_dxf(_save(doc, tmp_path))
	assert facts.is_flat_pattern
	assert facts.cut_length_mm.value == pytest.approx(180 * 2 + 80 * 2 + 2 * math.pi * 10, abs=0.01)
	assert facts.pierces == 1


def test_open_chain_is_not_flat(tmp_path):
	doc = _new_doc()
	msp = doc.modelspace()
	msp.add_line((0, 0), (200, 0))
	msp.add_line((200, 0), (200, 100))
	msp.add_line((200, 100), (0, 100))
	msp.add_line((0, 99), (0, 0))
	facts = read_dxf(_save(doc, tmp_path))
	assert not facts.is_flat_pattern
	assert facts.cut_length_mm is None
	assert "open" in facts.reason


def test_loop_outside_outer_is_not_flat(tmp_path):
	doc = _flat_doc()
	doc.modelspace().add_circle((500, 50), 5)
	facts = read_dxf(_save(doc, tmp_path))
	assert not facts.is_flat_pattern
	assert "outside outer boundary" in facts.reason


def test_unreadable_file_raises(tmp_path):
	garbage = tmp_path / "bad.dxf"
	garbage.write_text("not a dxf")
	with pytest.raises(DxfReadError):
		read_dxf(garbage)
	with pytest.raises(DxfReadError):
		read_dxf(tmp_path / "missing.dxf")


def test_circle_in_l_shape_notch_is_not_flat(tmp_path):
	doc = _new_doc()
	doc.modelspace().add_lwpolyline([(0, 0), (100, 0), (100, 40), (40, 40), (40, 100), (0, 100)], close=True)
	doc.modelspace().add_circle((70, 70), 5)
	facts = read_dxf(_save(doc, tmp_path))
	assert not facts.is_flat_pattern
	assert "outside outer boundary" in facts.reason


def test_duplicate_loops_are_not_flat(tmp_path):
	doc = _new_doc()
	doc.modelspace().add_lwpolyline(RECTANGLE, close=True)
	doc.modelspace().add_lwpolyline(RECTANGLE, close=True)
	facts = read_dxf(_save(doc, tmp_path))
	assert not facts.is_flat_pattern
	assert "duplicate/overlapping" in facts.reason


def test_nested_concentric_hole_is_flat(tmp_path):
	doc = _new_doc()
	doc.modelspace().add_lwpolyline(RECTANGLE, close=True)
	doc.modelspace().add_lwpolyline([(50, 25), (150, 25), (150, 75), (50, 75)], close=True)
	facts = read_dxf(_save(doc, tmp_path))
	assert facts.is_flat_pattern
	assert facts.pierces == 2
	assert facts.cut_length_mm.value == pytest.approx(600 + 300)


def _rectangle_with_units(tmp_path, units):
	doc = _new_doc()
	doc.units = units
	doc.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 5), (0, 5)], close=True)
	return read_dxf(_save(doc, tmp_path))


def test_inch_units_convert_to_mm(tmp_path):
	facts = _rectangle_with_units(tmp_path, 1)
	assert facts.cut_length_mm.value == pytest.approx(30 * 25.4)
	assert facts.bbox_mm == pytest.approx((254.0, 127.0))


def test_mm_units_unchanged(tmp_path):
	facts = _rectangle_with_units(tmp_path, 4)
	assert facts.cut_length_mm.value == pytest.approx(30)
	assert facts.bbox_mm == pytest.approx((10, 5))


def test_unitless_assumed_mm(tmp_path):
	facts = _rectangle_with_units(tmp_path, 0)
	assert facts.cut_length_mm.value == pytest.approx(30)
	assert "assumed mm" in facts.cut_length_mm.source
	assert "assumed mm" in facts.reason


def test_unsupported_units_not_flat(tmp_path):
	facts = _rectangle_with_units(tmp_path, 21)
	assert not facts.is_flat_pattern
	assert "unsupported units" in facts.reason
