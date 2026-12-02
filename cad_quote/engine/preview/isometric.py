import io
import math

from PIL import Image, ImageDraw

from cad_quote.engine.preview.checks import PreviewError

BACKGROUND = (255, 255, 255)
BASE_COLOUR = (150, 163, 178)
AMBIENT, DIFFUSE = 0.34, 0.66
MARGIN_FRACTION = 0.06
SUPERSAMPLE = 3


def dot(first, second) -> float:
	return first[0] * second[0] + first[1] * second[1] + first[2] * second[2]


def normalized(vector: tuple[float, float, float]) -> tuple[float, float, float]:
	length = math.sqrt(dot(vector, vector))
	return (vector[0] / length, vector[1] / length, vector[2] / length)


VIEW = normalized((1, -1, 1))
RIGHT = normalized((1, 1, 0))
UP = normalized((-1, 1, 2))
LIGHT = normalized((1, -2, 3))


def project_isometric(vertices: list[float]) -> list[tuple[float, float, float]]:
	"""(screen x, screen y pointing down, depth towards the viewer) of each Z-up model vertex."""
	points = []
	for start in range(0, len(vertices), 3):
		point = vertices[start : start + 3]
		points.append((dot(point, RIGHT), -dot(point, UP), dot(point, VIEW)))
	return points


def get_triangles(mesh: dict) -> list[tuple]:
	"""(depth, shade, three projected corners) of every triangle of every solid."""
	triangles = []
	for solid in mesh["solids"]:
		vertices, indices = solid["vertices"], solid["indices"]
		points = project_isometric(vertices)
		for start in range(0, len(indices), 3):
			corners = indices[start : start + 3]
			model = [vertices[3 * index : 3 * index + 3] for index in corners]
			projected = [points[index] for index in corners]
			depth = sum(point[2] for point in projected) / 3
			triangles.append((depth, get_shade(model), [point[:2] for point in projected]))
	if not triangles:
		raise PreviewError("mesh has no triangles to draw")
	return triangles


def get_shade(model: list[list[float]]) -> tuple[int, int, int]:
	"""Flat Lambert shade; flipped normals light the same, so sloppy winding still reads."""
	first, second, third = model
	edge_one = [second[axis] - first[axis] for axis in range(3)]
	edge_two = [third[axis] - first[axis] for axis in range(3)]
	normal = (
		edge_one[1] * edge_two[2] - edge_one[2] * edge_two[1],
		edge_one[2] * edge_two[0] - edge_one[0] * edge_two[2],
		edge_one[0] * edge_two[1] - edge_one[1] * edge_two[0],
	)
	length = math.sqrt(dot(normal, normal)) or 1.0
	intensity = AMBIENT + DIFFUSE * abs(dot(normal, LIGHT)) / length
	return tuple(min(255, round(channel * intensity * 1.35)) for channel in BASE_COLOUR)


def get_transform(triangles: list[tuple], width: int, height: int):
	"""Scale and offset that fit every projected corner inside the margins, centred."""
	xs = [corner[0] for triangle in triangles for corner in triangle[2]]
	ys = [corner[1] for triangle in triangles for corner in triangle[2]]
	margin = MARGIN_FRACTION * min(width, height)
	span_x, span_y = max(xs) - min(xs) or 1.0, max(ys) - min(ys) or 1.0
	scale = min((width - 2 * margin) / span_x, (height - 2 * margin) / span_y)
	offset_x = (width - span_x * scale) / 2 - min(xs) * scale
	offset_y = (height - span_y * scale) / 2 - min(ys) * scale
	return lambda corner: (corner[0] * scale + offset_x, corner[1] * scale + offset_y)


def mesh_to_isometric_png(mesh: dict, width: int = 960, height: int = 720) -> bytes:
	"""Shaded isometric view (Z up) of a step_to_mesh result as PNG, drawn far to near."""
	triangles = sorted(get_triangles(mesh), key=lambda triangle: triangle[0])
	large = (width * SUPERSAMPLE, height * SUPERSAMPLE)
	to_pixels = get_transform(triangles, *large)
	image = Image.new("RGB", large, BACKGROUND)
	draw = ImageDraw.Draw(image)
	for _, shade, corners in triangles:
		draw.polygon([to_pixels(corner) for corner in corners], fill=shade, outline=shade)
	image = image.resize((width, height), Image.Resampling.LANCZOS)
	buffer = io.BytesIO()
	image.save(buffer, format="PNG", optimize=True)
	return buffer.getvalue()
