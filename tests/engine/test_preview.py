import struct
import xml.etree.ElementTree as ElementTree
from unittest.mock import patch

import ezdxf
import pytest

from cad_quote.engine.models import BomRow, DrawingFacts, MatchResult, SolidFacts
from cad_quote.engine.preview.bom import build_bom_preview, get_copies
from cad_quote.engine.preview.checks import PreviewError, PreviewLimitError
from cad_quote.engine.preview.dxf_svg import render_dxf_svg
from cad_quote.engine.preview.pdf_png import count_pdf_pages, render_pdf_page
from cad_quote.engine.preview.step_mesh import build_step_mesh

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
	root = ElementTree.fromstring(render_dxf_svg(dxf_path(assembly)))
	assert root.tag == f"{SVG_NAMESPACE}svg"
	assert root.get("viewBox") == view_box
	assert root.get("width") == width
	assert len(root.findall(f".//{SVG_NAMESPACE}path")) > 50


def test_dxf_svg_draws_black_on_white(dxf_path):
	text = render_dxf_svg(dxf_path("031"))
	assert "stroke: #000000" in text
	assert "#ffffff" in text.lower()
	assert "<script" not in text


def test_dxf_svg_refuses_too_many_entities(dxf_path):
	with pytest.raises(PreviewError, match="more than 50 entities"):
		render_dxf_svg(dxf_path("031"), max_entities=50)


def test_dxf_svg_refuses_a_large_file(dxf_path):
	with pytest.raises(PreviewError, match="larger than"):
		render_dxf_svg(dxf_path("031"), max_bytes=1000)


def test_dxf_svg_refuses_a_large_drawing(dxf_path):
	with pytest.raises(PreviewError, match="too large to preview"):
		render_dxf_svg(dxf_path("031"), max_svg_bytes=1000)


def test_unreadable_dxf_raises_preview_error(tmp_path):
	path = tmp_path / "broken.dxf"
	path.write_text("0\nSECTION\n2\nNOPE\n")
	with pytest.raises(PreviewError, match=r"broken\.dxf"):
		render_dxf_svg(path)


def test_empty_dxf_says_there_is_nothing_to_draw(tmp_path):
	path = tmp_path / "empty.dxf"
	ezdxf.new().saveas(path)
	with pytest.raises(PreviewError, match="nothing to draw"):
		render_dxf_svg(path)


@pytest.mark.parametrize(
	("assembly", "triangles", "low", "high"),
	[
		("031", [812, 572, 524], (0.0, -57.09, -67.6), (272.36, 28.0, 5.92)),
		("041", [656, 572, 524, 188], (-331.3, -57.09, -2.6), (0.0, 28.0, 131.83)),
	],
)
def test_step_mesh_has_one_mesh_per_solid(step_path, assembly, triangles, low, high):
	mesh = build_step_mesh(step_path(assembly))
	assert [solid["index"] for solid in mesh["solids"]] == list(range(len(triangles)))
	assert [len(solid["indices"]) // 3 for solid in mesh["solids"]] == pytest.approx(triangles, rel=0.05)
	assert mesh["triangles"] == sum(len(solid["indices"]) // 3 for solid in mesh["solids"])
	assert mesh["bbox"]["min"] == pytest.approx(low, abs=0.05)
	assert mesh["bbox"]["max"] == pytest.approx(high, abs=0.05)


def test_step_mesh_indices_point_at_vertices(step_path):
	for solid in build_step_mesh(step_path("031"))["solids"]:
		vertex_count = len(solid["vertices"]) // 3
		assert len(solid["vertices"]) % 3 == 0
		assert len(solid["indices"]) % 3 == 0
		assert 0 <= min(solid["indices"]) and max(solid["indices"]) < vertex_count
		assert all(round(value, 2) == value for value in solid["vertices"])


def test_step_mesh_refuses_too_many_triangles(step_path):
	with pytest.raises(PreviewError, match="more than 1000 triangles"):
		build_step_mesh(step_path("031"), max_triangles=1000)


def test_step_mesh_refuses_a_slow_file(step_path):
	with pytest.raises(PreviewLimitError, match="longer than 0"):
		build_step_mesh(step_path("031"), max_seconds=0)


def test_unreadable_step_raises_preview_error(tmp_path):
	path = tmp_path / "broken.step"
	path.write_text("ISO-10303-21;\nnot a step file\n")
	with pytest.raises(PreviewError, match=r"broken\.step"):
		build_step_mesh(path)


@pytest.mark.parametrize(("assembly", "pages"), [("031", 4), ("041", 5)])
def test_pdf_page_count(pdf_path, assembly, pages):
	assert count_pdf_pages(pdf_path(assembly)) == pages


@pytest.mark.parametrize(("page", "scale"), [(0, 1.0), (3, 0.5)])
def test_pdf_page_renders_a_png_of_the_sheet_size(pdf_path, page, scale):
	width, height = get_png_size(render_pdf_page(pdf_path("031"), page, scale))
	assert width == pytest.approx(A3_POINTS[0] * scale, abs=1)
	assert height == pytest.approx(A3_POINTS[1] * scale, abs=1)


def test_pdf_page_out_of_range_is_refused(pdf_path):
	with pytest.raises(PreviewError, match="page 5 of 4"):
		render_pdf_page(pdf_path("031"), 4)


@pytest.mark.parametrize("scale", [0, 10])
def test_pdf_scale_out_of_range_is_refused(pdf_path, scale):
	with pytest.raises(PreviewError, match="scale"):
		render_pdf_page(pdf_path("031"), 0, scale)


def test_unreadable_pdf_raises_preview_error(tmp_path):
	path = tmp_path / "broken.pdf"
	path.write_bytes(b"%PDF-1.7\nnot really\n")
	with pytest.raises(PreviewError, match=r"broken\.pdf"):
		count_pdf_pages(path)


def test_bom_preview_matches_every_031_part_to_a_solid(pdf_path, step_path):
	bom = build_bom_preview(pdf_path("031"), step_path("031"))
	assert bom["drawing_number"] == "CA147-180-031-000"
	assert bom["revision"] == "B"
	by_part = {row["part_number"][-7:]: row for row in bom["rows"]}
	assert set(by_part) == {"030-003", "030-005", "030-006"}
	assert sorted(row["solid_index"] for row in bom["rows"]) == [0, 1, 2]
	assert by_part["030-003"]["net_weight_g"] == pytest.approx(420.16)
	assert by_part["030-003"]["match"] == "mass"
	assert [row["solid_indexes"] for row in bom["rows"]] == [[row["solid_index"]] for row in bom["rows"]]
	assert bom["unmatched_solids"] == []


def test_bom_preview_solid_of_the_heaviest_part_is_the_largest_mesh(pdf_path, step_path):
	bom = build_bom_preview(pdf_path("031"), step_path("031"))
	mesh = build_step_mesh(step_path("031"))
	heaviest = max(bom["rows"], key=lambda row: row["net_weight_g"] or 0)
	largest = max(mesh["solids"], key=lambda solid: len(solid["indices"]))
	assert heaviest["solid_index"] == largest["index"]


def test_bom_preview_without_step_has_no_solids(pdf_path):
	bom = build_bom_preview(pdf_path("041"), None)
	assert len(bom["rows"]) == 4
	assert {row["solid_index"] for row in bom["rows"]} == {None}
	assert {row["match"] for row in bom["rows"]} == {None}


def make_minsert_dxf(tmp_path, rows: int, columns: int):
	document = ezdxf.new()
	block = document.blocks.new("TEN_LINES")
	for offset in range(10):
		block.add_line((0, offset), (5, offset))
	insert = document.modelspace().add_blockref("TEN_LINES", (0, 0))
	insert.dxf.row_count, insert.dxf.row_spacing = rows, 10
	insert.dxf.column_count, insert.dxf.column_spacing = columns, 10
	path = tmp_path / "minsert.dxf"
	document.saveas(path)
	return path


def test_dxf_block_expansion_is_counted_before_drawing(tmp_path):
	path = make_minsert_dxf(tmp_path, 200, 200)
	with pytest.raises(PreviewError, match="more than 200000 entities"):
		render_dxf_svg(path)


def test_dxf_small_block_array_renders(tmp_path):
	assert "<svg" in render_dxf_svg(make_minsert_dxf(tmp_path, 2, 3))


def test_dxf_self_referencing_block_is_refused(tmp_path):
	document = ezdxf.new()
	document.blocks.new("LOOP").add_blockref("LOOP", (1, 1))
	document.modelspace().add_blockref("LOOP", (0, 0))
	path = tmp_path / "loop.dxf"
	document.saveas(path)
	with pytest.raises(PreviewError, match="nested deeper than 16"):
		render_dxf_svg(path)


def test_dxf_images_are_never_opened(tmp_path):
	image_path = tmp_path / "secret.png"
	image_path.write_bytes(b"\x89PNG\r\n\x1a\n")
	document = ezdxf.new()
	image_definition = document.add_image_def(filename=str(image_path), size_in_pixel=(10, 10))
	msp = document.modelspace()
	msp.add_image(image_definition, insert=(0, 0), size_in_units=(10, 10))
	msp.add_line((0, 0), (20, 20))
	path = tmp_path / "image.dxf"
	document.saveas(path)
	with patch("PIL.Image.open") as image_open:
		text = render_dxf_svg(path)
	image_open.assert_not_called()
	assert str(tmp_path) not in text


def make_solid(index: int, volume: float) -> SolidFacts:
	return SolidFacts(index, volume, 1.0, (1.0, 1.0, 1.0), 6, 0)


def make_bom_row(part_number: str, quantity: int) -> BomRow:
	return BomRow(1, part_number, "A", "PART", "", "SS304", "", 1.6, 10.0, 10.0, quantity)


@pytest.mark.parametrize(("quantity", "copies"), [(1, []), (2, [1]), (3, [1, 2])])
def test_further_instances_of_a_quantity_row_are_equal_volume_solids(quantity, copies):
	solids = [make_solid(0, 1000), make_solid(1, 1005), make_solid(2, 999), make_solid(3, 500)]
	drawing = DrawingFacts("D", "A", "ASSEMBLY", None, bom=[make_bom_row("P1", quantity)])
	match = MatchResult({"P1": solids[0]}, unmatched_solids=[1, 2, 3])
	assert get_copies(drawing, match, solids).get("P1", []) == copies
