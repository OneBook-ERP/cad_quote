import io
import struct

import pytest
from PIL import Image

from cad_quote.engine.preview.checks import PreviewError
from cad_quote.engine.preview.isometric import BACKGROUND, mesh_to_isometric_png, project_isometric
from cad_quote.engine.preview.step_mesh import step_to_mesh

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
CUBE_VERTICES = [0, 0, 0, 10, 0, 0, 10, 10, 0, 0, 10, 0, 0, 0, 10, 10, 0, 10, 10, 10, 10, 0, 10, 10]
CUBE_INDICES = [
	*(0, 2, 1, 0, 3, 2),
	*(4, 5, 6, 4, 6, 7),
	*(0, 1, 5, 0, 5, 4),
	*(2, 3, 7, 2, 7, 6),
	*(1, 2, 6, 1, 6, 5),
	*(0, 4, 7, 0, 7, 3),
]


def get_cube_mesh() -> dict:
	return {"solids": [{"index": 0, "vertices": CUBE_VERTICES, "indices": CUBE_INDICES}]}


def get_image(data: bytes) -> Image.Image:
	assert data[:8] == PNG_SIGNATURE
	return Image.open(io.BytesIO(data)).convert("RGB")


def get_colours(image: Image.Image) -> dict[tuple, int]:
	return {colour: count for count, colour in image.getcolors(image.width * image.height)}


def count_drawn_pixels(image: Image.Image) -> int:
	return sum(count for colour, count in get_colours(image).items() if colour != BACKGROUND)


def test_isometric_projection_puts_z_up_and_the_near_corner_first():
	points = project_isometric([0, 0, 0, 0, 0, 10, 10, 10, 10])
	(_, low_y, near_depth), (_, high_y, _), (_, _, far_depth) = points
	assert high_y < low_y
	assert near_depth != far_depth


def test_cube_renders_at_the_requested_size_with_three_shades():
	image = get_image(mesh_to_isometric_png(get_cube_mesh(), width=300, height=200))
	assert image.size == (300, 200)
	assert count_drawn_pixels(image) > 0.15 * 300 * 200
	assert len(set(get_colours(image)) - {BACKGROUND}) >= 3


def test_render_is_deterministic():
	mesh = get_cube_mesh()
	assert mesh_to_isometric_png(mesh, 200, 150) == mesh_to_isometric_png(mesh, 200, 150)


def test_drawing_fills_the_frame_with_a_margin():
	image = get_image(mesh_to_isometric_png(get_cube_mesh(), width=400, height=400))
	left, top, right, bottom = Image.eval(image, lambda value: 255 - value).getbbox()
	assert left > 0 and top > 0 and right < 400 and bottom < 400
	assert max(right - left, bottom - top) > 0.8 * 400


@pytest.mark.parametrize("assembly", ["031", "041"])
def test_ca147_assembly_renders(step_path, assembly):
	data = mesh_to_isometric_png(step_to_mesh(step_path(assembly)), width=640, height=480)
	assert struct.unpack(">II", data[16:24]) == (640, 480)
	assert count_drawn_pixels(get_image(data)) > 0.1 * 640 * 480


def test_empty_mesh_raises_preview_error():
	with pytest.raises(PreviewError, match="no triangles"):
		mesh_to_isometric_png({"solids": []}, 100, 100)
