from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_WIRE
from OCP.TopoDS import TopoDS

from cad_quote.engine.models import Derived, SheetFeatures, SolidFacts
from cad_quote.engine.step_reader import get_sub_shapes

MAX_SHEET_THICKNESS_MM = 6.0
DISTANCE_TOLERANCE_MM = 0.01
PARALLEL_TOLERANCE = 1e-6
VOLUME_TOLERANCE = 0.05
PLAIN_BEND_FACE_EDGES = 4
Vector = tuple[float, float, float]


@dataclass(frozen=True)
class PlaneFace:
	"""A planar face with its outward normal and plane offset along that normal."""

	normal: Vector
	offset: float
	area: float
	inner_wires: int


@dataclass(frozen=True)
class CylinderFace:
	"""A cylindrical face with its axis line, radius, axial length and boundary topology."""

	location: Vector
	axis: Vector
	radius: float
	length: float
	area: float
	inner_wires: int
	edges: int


def _dot(first: Vector, second: Vector) -> float:
	return sum(a * b for a, b in zip(first, second, strict=True))


def _vector(gp_object: Any) -> Vector:
	return (gp_object.X(), gp_object.Y(), gp_object.Z())


def _face_area(face: Any) -> float:
	properties = GProp_GProps()
	BRepGProp.SurfaceProperties_s(face, properties)
	return properties.Mass()


def _plane_face(face: Any, surface: BRepAdaptor_Surface) -> PlaneFace:
	position = surface.Plane().Position()
	sign = -1.0 if face.Orientation() == TopAbs_REVERSED else 1.0
	normal = tuple(sign * value for value in _vector(position.Direction()))
	wires = len(get_sub_shapes(face, TopAbs_WIRE))
	return PlaneFace(normal, _dot(normal, _vector(position.Location())), _face_area(face), wires - 1)


def _cylinder_face(face: Any, surface: BRepAdaptor_Surface) -> CylinderFace:
	cylinder = surface.Cylinder()
	axis = cylinder.Position()
	length = surface.LastVParameter() - surface.FirstVParameter()
	return CylinderFace(
		location=_vector(axis.Location()),
		axis=_vector(axis.Direction()),
		radius=cylinder.Radius(),
		length=length,
		area=_face_area(face),
		inner_wires=len(get_sub_shapes(face, TopAbs_WIRE)) - 1,
		edges=len(get_sub_shapes(face, TopAbs_EDGE)),
	)


def classify_faces(shape: Any) -> tuple[list[PlaneFace], list[CylinderFace]]:
	"""Split a shape's faces into planes and cylinders; other surface types are ignored."""
	planes, cylinders = [], []
	for item in get_sub_shapes(shape, TopAbs_FACE):
		face = TopoDS.Face(item)
		surface = BRepAdaptor_Surface(face)
		if surface.GetType() == GeomAbs_Plane:
			planes.append(_plane_face(face, surface))
		elif surface.GetType() == GeomAbs_Cylinder:
			cylinders.append(_cylinder_face(face, surface))
	return planes, cylinders


def get_material_spacing(first: PlaneFace, second: PlaneFace) -> float | None:
	"""Distance across material between two opposite-facing planes, or None if they do not enclose it."""
	if _dot(first.normal, second.normal) > -1 + PARALLEL_TOLERANCE:
		return None
	spacing = first.offset + second.offset
	return spacing if spacing > DISTANCE_TOLERANCE_MM else None


def get_dominant_spacing(planes: list[PlaneFace]) -> float | None:
	"""Material spacing shared by the largest area of opposite plane pairs."""
	weights: dict[float, float] = defaultdict(float)
	spacings: dict[float, list[float]] = defaultdict(list)
	for position, first in enumerate(planes):
		for second in planes[position + 1 :]:
			spacing = get_material_spacing(first, second)
			if spacing is not None:
				key = round(spacing, 2)
				weights[key] += min(first.area, second.area)
				spacings[key].append(spacing)
	if not weights:
		return None
	dominant = max(weights, key=weights.__getitem__)
	return sum(spacings[dominant]) / len(spacings[dominant])


def get_sheet_planes(planes: list[PlaneFace], thickness: float) -> list[PlaneFace]:
	"""Planes that have an opposite face one plate thickness away."""
	return [
		plane
		for plane in planes
		if any(
			abs((get_material_spacing(plane, other) or 0.0) - thickness) <= DISTANCE_TOLERANCE_MM
			for other in planes
		)
	]


def is_coaxial(first: CylinderFace, second: CylinderFace) -> bool:
	"""True when both cylinders lie on the same axis line."""
	if abs(_dot(first.axis, second.axis)) < 1 - PARALLEL_TOLERANCE:
		return False
	offset = tuple(b - a for a, b in zip(first.location, second.location, strict=True))
	along = _dot(offset, first.axis)
	return _dot(offset, offset) - along * along <= DISTANCE_TOLERANCE_MM**2


def get_axis_groups(cylinders: list[CylinderFace]) -> list[list[CylinderFace]]:
	"""Group cylinders that share one axis line."""
	groups: list[list[CylinderFace]] = []
	for cylinder in cylinders:
		group = next((group for group in groups if is_coaxial(group[0], cylinder)), None)
		if group is None:
			groups.append([cylinder])
		else:
			group.append(cylinder)
	return groups


def get_bend_groups(cylinders: list[CylinderFace], thickness: float) -> list[list[CylinderFace]]:
	"""Coaxial inner/outer cylinder groups running along the sheet; hole walls (length ≈ t) are skipped."""
	long_cylinders = [cylinder for cylinder in cylinders if cylinder.length > 2 * thickness]
	return get_axis_groups(long_cylinders)


def get_bend_problem(bend_groups: list[list[CylinderFace]], thickness: float) -> str | None:
	"""Describe a bend whose inner and outer radii do not differ by the plate thickness."""
	for group in bend_groups:
		radii = sorted({round(cylinder.radius, 3) for cylinder in group})
		if len(radii) != 2:
			return f"long cylindrical faces with radii {radii} mm are not an inner/outer bend pair"
		if abs(radii[1] - radii[0] - thickness) > DISTANCE_TOLERANCE_MM:
			return f"bend radii {radii} mm do not differ by the plate thickness {thickness:.3f} mm"
	return None


def get_bend_cut_problem(bend_groups: list[list[CylinderFace]]) -> str | None:
	"""Describe a hole or cut-out that crosses a bend; a plain bend face is one loop of four edges."""
	for group in bend_groups:
		if any(face.inner_wires or face.edges != PLAIN_BEND_FACE_EDGES for face in group):
			return "feature crosses a bend; pierce count not reliable"
	return None


def get_volume_problem(
	solid: SolidFacts, thickness: float, sheet_planes: list[PlaneFace], bend_groups: list[list[CylinderFace]]
) -> str | None:
	"""Describe a solid whose volume is not its sheet faces' area times thickness."""
	bend_area = sum(cylinder.area for group in bend_groups for cylinder in group)
	sheet_volume = thickness * (sum(plane.area for plane in sheet_planes) + bend_area) / 2
	ratio = solid.volume_mm3 / sheet_volume if sheet_volume else float("inf")
	if abs(ratio - 1) > VOLUME_TOLERANCE:
		return f"volume is {ratio:.2f} times the constant-thickness sheet volume; thickness is not constant"
	return None


def get_through_cut_problem(sheet_planes: list[PlaneFace]) -> str | None:
	"""Describe inner loops that do not pair up as through-cuts across both sheet sides."""
	inner_loops = sum(plane.inner_wires for plane in sheet_planes)
	if inner_loops % 2:
		return f"{inner_loops} inner loops on the sheet faces do not pair into through-cuts"
	return None


def get_pierce_count(sheet_planes: list[PlaneFace]) -> int:
	"""Inner loops of the sheet faces (each through-cut shows on both sides) plus one outer contour."""
	return sum(plane.inner_wires for plane in sheet_planes) // 2 + 1


def analyze_sheet_metal(solid: SolidFacts) -> SheetFeatures:
	"""Measure thickness, bends and pierces of a sheet-metal solid, or explain why it is unsupported."""
	planes, cylinders = classify_faces(solid.shape)
	thickness = get_dominant_spacing(planes)
	if thickness is None or thickness > MAX_SHEET_THICKNESS_MM:
		found = "none" if thickness is None else f"{thickness:.2f} mm"
		return SheetFeatures(unsupported_reason=f"no sheet thickness ≤ {MAX_SHEET_THICKNESS_MM} mm ({found})")
	bend_groups = get_bend_groups(cylinders, thickness)
	sheet_planes = get_sheet_planes(planes, thickness)
	problem = (
		get_bend_cut_problem(bend_groups)
		or get_bend_problem(bend_groups, thickness)
		or get_volume_problem(solid, thickness, sheet_planes, bend_groups)
		or get_through_cut_problem(sheet_planes)
	)
	if problem:
		return SheetFeatures(unsupported_reason=problem)
	return SheetFeatures(
		thickness_mm=Derived(round(thickness, 3), "measured", "STEP: dominant parallel-face spacing"),
		bends=Derived(len(bend_groups), "measured", "STEP: coaxial inner/outer bend cylinders"),
		pierces=Derived(
			get_pierce_count(sheet_planes), "measured", "STEP: inner loops on sheet faces + outer contour"
		),
	)
