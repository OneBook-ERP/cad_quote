import struct
import xml.etree.ElementTree as ElementTree

import ezdxf
import pytest

from cad_quote.engine.preview.bom import get_bom_preview
from cad_quote.engine.preview.checks import PreviewError
from cad_quote.engine.preview.dxf_svg import dxf_to_svg
from cad_quote.engine.preview.pdf_png import get_pdf_page_count, pdf_page_to_png
from cad_quote.engine.preview.step_mesh import step_to_mesh

SVG_NAMESPACE = "{http://www.w3.org/2000/svg}"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
A3_POINTS = (1190.55, 841.89)


def get_png_size(data: bytes) -> tuple[int, int]:
	assert data[:8] == PNG_SIGNATURE
	return struct.unpack(">II", data[16:24])


@pytest.mark.parametrize(
	("assembly", "view_box", "width"),
	[("031", "0 0 1000000 944444", "293.4mm"), ("041", "0 0 1000000 811928", "425.9mm")],
)
def test_dxf_svg_is_well_formed_with_the_drawing_extent(dxf_path, assembly, view_box, width):
	root = ElementTree.fromstring(dxf_to_svg(dxf_path(assembly)))
	assert root.tag == f"{SVG_NAMESPACE}svg"
	assert root.get("viewBox") == view_box
	assert root.get("width") == width
	assert len(root.findall(f".//{SVG_NAMESPACE}path")) > 50


def test_dxf_svg_draws_black_on_white(dxf_path):
	text = dxf_to_svg(dxf_path("031"))
	assert "stroke: #000000" in text
	assert "#ffffff" in text.lower()
	assert "<script" not in text


def test_dxf_svg_refuses_too_many_entities(dxf_path):
	with pytest.raises(PreviewError, match="more than 50 entities"):
		dxf_to_svg(dxf_path("031"), max_entities=50)


def test_dxf_svg_refuses_a_large_file(dxf_path):
	with pytest.raises(PreviewError, match="larger than"):
		dxf_to_svg(dxf_path("031"), max_bytes=1000)


def test_dxf_svg_refuses_a_large_drawing(dxf_path):
	with pytest.raises(PreviewError, match="too large to preview"):
		dxf_to_svg(dxf_path("031"), max_svg_bytes=1000)


def test_unreadable_dxf_raises_preview_error(tmp_path):
	path = tmp_path / "broken.dxf"
	path.write_text("0\nSECTION\n2\nNOPE\n")
	with pytest.raises(PreviewError, match=r"broken\.dxf"):
		dxf_to_svg(path)


def test_empty_dxf_says_there_is_nothing_to_draw(tmp_path):
	path = tmp_path / "empty.dxf"
	ezdxf.new().saveas(path)
	with pytest.raises(PreviewError, match="nothing to draw"):
		dxf_to_svg(path)


@pytest.mark.parametrize(
	("assembly", "triangles", "low", "high"),
	[
		("031", [812, 572, 524], (0.0, -57.09, -67.6), (272.36, 28.0, 5.92)),
		("041", [656, 572, 524, 188], (-331.3, -57.09, -2.6), (0.0, 28.0, 131.83)),
	],
)
def test_step_mesh_has_one_mesh_per_solid(step_path, assembly, triangles, low, high):
	mesh = step_to_mesh(step_path(assembly))
	assert [solid["index"] for solid in mesh["solids"]] == list(range(len(triangles)))
	assert [len(solid["indices"]) // 3 for solid in mesh["solids"]] == pytest.approx(triangles, rel=0.05)
	assert mesh["triangles"] == sum(len(solid["indices"]) // 3 for solid in mesh["solids"])
	assert mesh["bbox"]["min"] == pytest.approx(low, abs=0.05)
	assert mesh["bbox"]["max"] == pytest.approx(high, abs=0.05)


def test_step_mesh_indices_point_at_vertices(step_path):
	for solid in step_to_mesh(step_path("031"))["solids"]:
		vertex_count = len(solid["vertices"]) // 3
		assert len(solid["vertices"]) % 3 == 0
		assert len(solid["indices"]) % 3 == 0
		assert 0 <= min(solid["indices"]) and max(solid["indices"]) < vertex_count
		assert all(round(value, 2) == value for value in solid["vertices"])


def test_step_mesh_refuses_too_many_triangles(step_path):
	with pytest.raises(PreviewError, match="more than 1000 triangles"):
		step_to_mesh(step_path("031"), max_triangles=1000)


def test_step_mesh_refuses_a_slow_file(step_path):
	with pytest.raises(PreviewError, match="longer than 0"):
		step_to_mesh(step_path("031"), max_seconds=0)


def test_unreadable_step_raises_preview_error(tmp_path):
	path = tmp_path / "broken.step"
	path.write_text("ISO-10303-21;\nnot a step file\n")
	with pytest.raises(PreviewError, match=r"broken\.step"):
		step_to_mesh(path)


@pytest.mark.parametrize(("assembly", "pages"), [("031", 4), ("041", 5)])
def test_pdf_page_count(pdf_path, assembly, pages):
	assert get_pdf_page_count(pdf_path(assembly)) == pages


@pytest.mark.parametrize(("page", "scale"), [(0, 1.0), (3, 0.5)])
def test_pdf_page_renders_a_png_of_the_sheet_size(pdf_path, page, scale):
	width, height = get_png_size(pdf_page_to_png(pdf_path("031"), page, scale))
	assert width == pytest.approx(A3_POINTS[0] * scale, abs=1)
	assert height == pytest.approx(A3_POINTS[1] * scale, abs=1)


def test_pdf_page_out_of_range_is_refused(pdf_path):
	with pytest.raises(PreviewError, match="page 5 of 4"):
		pdf_page_to_png(pdf_path("031"), 4)


@pytest.mark.parametrize("scale", [0, 10])
def test_pdf_scale_out_of_range_is_refused(pdf_path, scale):
	with pytest.raises(PreviewError, match="scale"):
		pdf_page_to_png(pdf_path("031"), 0, scale)


def test_unreadable_pdf_raises_preview_error(tmp_path):
	path = tmp_path / "broken.pdf"
	path.write_bytes(b"%PDF-1.7\nnot really\n")
	with pytest.raises(PreviewError, match=r"broken\.pdf"):
		get_pdf_page_count(path)


def test_bom_preview_matches_every_031_part_to_a_solid(pdf_path, step_path):
	bom = get_bom_preview(pdf_path("031"), step_path("031"))
	assert bom["drawing_number"] == "CA147-180-031-000"
	assert bom["revision"] == "B"
	by_part = {row["part_number"][-7:]: row for row in bom["rows"]}
	assert set(by_part) == {"030-003", "030-005", "030-006"}
	assert sorted(row["solid_index"] for row in bom["rows"]) == [0, 1, 2]
	assert by_part["030-003"]["net_weight_g"] == pytest.approx(420.16)
	assert by_part["030-003"]["match"] == "mass"
	assert bom["unmatched_solids"] == []


def test_bom_preview_solid_of_the_heaviest_part_is_the_largest_mesh(pdf_path, step_path):
	bom = get_bom_preview(pdf_path("031"), step_path("031"))
	mesh = step_to_mesh(step_path("031"))
	heaviest = max(bom["rows"], key=lambda row: row["net_weight_g"] or 0)
	largest = max(mesh["solids"], key=lambda solid: len(solid["indices"]))
	assert heaviest["solid_index"] == largest["index"]


def test_bom_preview_without_step_has_no_solids(pdf_path):
	bom = get_bom_preview(pdf_path("041"), None)
	assert len(bom["rows"]) == 4
	assert {row["solid_index"] for row in bom["rows"]} == {None}
	assert {row["match"] for row in bom["rows"]} == {None}
