from dataclasses import dataclass, field
from typing import Any

from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_WIRE
from OCP.TopoDS import TopoDS

from cad_quote.engine.step_reader import get_sub_shapes

OUTLINE_SAMPLES_PER_EDGE = 8
DISTANCE_TOLERANCE_MM = 0.01
PARALLEL_TOLERANCE = 1e-6
Vector = tuple[float, float, float]


@dataclass(frozen=True)
class PlaneFace:
	"""A planar face with its outward normal, plane offset along that normal and outer-boundary sample points."""

	normal: Vector
	offset: float
	area: float
	inner_wires: int
	outline: tuple[Vector, ...] = field(default=(), compare=False, repr=False)


@dataclass(frozen=True)
class CylinderFace:
	"""A cylindrical face with its axis line, radius, axial length, swept angle and boundary topology."""

	location: Vector
	axis: Vector
	radius: float
	length: float
	area: float
	inner_wires: int
	edges: int
	angle: float


def dot(first: Vector, second: Vector) -> float:
	return sum(a * b for a, b in zip(first, second, strict=True))


def cross(first: Vector, second: Vector) -> Vector:
	return (
		first[1] * second[2] - first[2] * second[1],
		first[2] * second[0] - first[0] * second[2],
		first[0] * second[1] - first[1] * second[0],
	)


def add_scaled(point: Vector, direction: Vector, scale: float) -> Vector:
	"""point + scale * direction."""
	return tuple(a + scale * b for a, b in zip(point, direction, strict=True))


def subtract(first: Vector, second: Vector) -> Vector:
	return tuple(a - b for a, b in zip(first, second, strict=True))


def get_material_spacing(first: PlaneFace, second: PlaneFace) -> float | None:
	"""Distance across material between two opposite-facing planes, or None if they do not enclose it."""
	if dot(first.normal, second.normal) > -1 + PARALLEL_TOLERANCE:
		return None
	spacing = first.offset + second.offset
	return spacing if spacing > DISTANCE_TOLERANCE_MM else None


def _vector(gp_object: Any) -> Vector:
	return (gp_object.X(), gp_object.Y(), gp_object.Z())


def _face_area(face: Any) -> float:
	properties = GProp_GProps()
	BRepGProp.SurfaceProperties_s(face, properties)
	return properties.Mass()


def _outline_points(face: Any) -> tuple[Vector, ...]:
	points = []
	for edge in get_sub_shapes(BRepTools.OuterWire_s(face), TopAbs_EDGE):
		curve = BRepAdaptor_Curve(TopoDS.Edge(edge))
		first, last = curve.FirstParameter(), curve.LastParameter()
		for step in range(OUTLINE_SAMPLES_PER_EDGE + 1):
			points.append(_vector(curve.Value(first + (last - first) * step / OUTLINE_SAMPLES_PER_EDGE)))
	return tuple(points)


def _plane_face(face: Any, surface: BRepAdaptor_Surface) -> PlaneFace:
	position = surface.Plane().Position()
	sign = -1.0 if face.Orientation() == TopAbs_REVERSED else 1.0
	normal = tuple(sign * value for value in _vector(position.Direction()))
	wires = len(get_sub_shapes(face, TopAbs_WIRE))
	offset = dot(normal, _vector(position.Location()))
	return PlaneFace(normal, offset, _face_area(face), wires - 1, _outline_points(face))


def _cylinder_face(face: Any, surface: BRepAdaptor_Surface) -> CylinderFace:
	cylinder = surface.Cylinder()
	axis = cylinder.Position()
	return CylinderFace(
		location=_vector(axis.Location()),
		axis=_vector(axis.Direction()),
		radius=cylinder.Radius(),
		length=surface.LastVParameter() - surface.FirstVParameter(),
		area=_face_area(face),
		inner_wires=len(get_sub_shapes(face, TopAbs_WIRE)) - 1,
		edges=len(get_sub_shapes(face, TopAbs_EDGE)),
		angle=surface.LastUParameter() - surface.FirstUParameter(),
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
