import math
from dataclasses import dataclass

from cad_quote.engine.models import Derived, SolidFacts
from cad_quote.engine.sheet_faces import (
	DISTANCE_TOLERANCE_MM,
	PARALLEL_TOLERANCE,
	CylinderFace,
	PlaneFace,
	Vector,
	add_scaled,
	cross,
	dot,
	get_material_spacing,
	subtract,
)

K_FACTOR = 0.33
TANGENT_TOLERANCE_MM = 0.05
Point2D = tuple[float, float]


@dataclass(frozen=True)
class Bend:
	"""Bend axis line, inner radius and swept angle in radians."""

	location: Vector
	axis: Vector
	inner_radius: float
	angle: float

	def get_allowance(self, thickness: float) -> float:
		"""Neutral-fibre arc length of the bend."""
		return self.angle * (self.inner_radius + K_FACTOR * thickness)


@dataclass(frozen=True)
class Fold:
	"""Lays a child face flat into its parent's mid-plane across one bend."""

	parent_tangent: Vector
	parent_direction: Vector
	child_tangent: Vector
	child_direction: Vector
	axis: Vector
	allowance: float

	def apply(self, point: Vector) -> Vector:
		offset = subtract(point, self.child_tangent)
		along_axis = add_scaled(self.parent_tangent, self.axis, dot(offset, self.axis))
		run = dot(offset, self.child_direction)
		return add_scaled(along_axis, self.parent_direction, -(self.allowance + run))


def get_bend(group: list[CylinderFace]) -> Bend:
	inner = min(group, key=lambda cylinder: cylinder.radius)
	return Bend(inner.location, inner.axis, inner.radius, inner.angle)


def get_tangent_point(face: PlaneFace, bend: Bend, thickness: float) -> Vector | None:
	"""Foot of the bend axis on the face's mid-plane when the face runs out of this bend."""
	if abs(dot(face.normal, bend.axis)) > PARALLEL_TOLERANCE:
		return None
	height = face.offset - thickness / 2 - dot(face.normal, bend.location)
	if abs(abs(height) - bend.inner_radius - thickness / 2) > DISTANCE_TOLERANCE_MM:
		return None
	tangent = add_scaled(bend.location, face.normal, height)
	across = cross(bend.axis, face.normal)
	if not any(abs(dot(subtract(point, tangent), across)) <= TANGENT_TOLERANCE_MM for point in face.outline):
		return None
	return tangent


def _pointing_away(direction: Vector, chord: Vector) -> Vector:
	return direction if dot(direction, chord) < 0 else tuple(-value for value in direction)


def get_fold(parent: PlaneFace, child: PlaneFace, bend: Bend, thickness: float) -> Fold | None:
	"""The fold that lays child flat into parent's plane, or None when the bend does not join them."""
	if abs(dot(parent.normal, child.normal)) > 1 - PARALLEL_TOLERANCE:
		return None
	parent_tangent = get_tangent_point(parent, bend, thickness)
	child_tangent = get_tangent_point(child, bend, thickness)
	if parent_tangent is None or child_tangent is None:
		return None
	chord = subtract(child_tangent, parent_tangent)
	return Fold(
		parent_tangent=parent_tangent,
		parent_direction=_pointing_away(cross(bend.axis, parent.normal), chord),
		child_tangent=child_tangent,
		child_direction=_pointing_away(
			cross(bend.axis, child.normal), subtract(parent_tangent, child_tangent)
		),
		axis=bend.axis,
		allowance=bend.get_allowance(thickness),
	)


def _find_fold(parent: PlaneFace, child: PlaneFace, bends: list[Bend], thickness: float) -> Fold | None:
	return next((fold for bend in bends if (fold := get_fold(parent, child, bend, thickness))), None)


def _lay_flat(point: Vector, folds: list[Fold]) -> Vector:
	for fold in folds:
		point = fold.apply(point)
	return point


def get_fold_chains(planes: list[PlaneFace], bends: list[Bend], thickness: float) -> dict[int, list[Fold]]:
	"""Folds from each reachable face back to the largest face, walking face to face across bends."""
	base = max(planes, key=lambda plane: plane.area)
	chains = {
		index: []
		for index, plane in enumerate(planes)
		if plane is base
		or abs((get_material_spacing(base, plane) or 0.0) - thickness) <= DISTANCE_TOLERANCE_MM
	}
	queue = list(chains)
	while queue:
		parent = queue.pop()
		for index, child in enumerate(planes):
			fold = None if index in chains else _find_fold(planes[parent], child, bends, thickness)
			if fold:
				chains[index] = [fold, *chains[parent]]
				queue.append(index)
	return chains


@dataclass(frozen=True)
class FlatPattern:
	"""Developed mid-plane outline points and bend-axis directions, all in the largest face's plane."""

	points: list[Vector]
	bend_axes: list[Vector]


def _laid_flat_axis(chain: list[Fold]) -> Vector:
	fold, rest = chain[0], chain[1:]
	start = _lay_flat(fold.parent_tangent, rest)
	return subtract(_lay_flat(add_scaled(fold.parent_tangent, fold.axis, 1.0), rest), start)


def unfold_sheet(
	planes: list[PlaneFace], bend_groups: list[list[CylinderFace]], thickness: float
) -> FlatPattern | None:
	"""Lay every sheet face and bend axis into the largest face's plane, or None if a face is unreachable."""
	chains = get_fold_chains(planes, [get_bend(group) for group in bend_groups], thickness)
	if len(chains) < len(planes):
		return None
	points = [
		_lay_flat(add_scaled(point, plane.normal, -thickness / 2), chains[index])
		for index, plane in enumerate(planes)
		for point in plane.outline
	]
	return FlatPattern(points, [_laid_flat_axis(chain) for chain in chains.values() if chain])


def _turn(origin: Point2D, first: Point2D, second: Point2D) -> float:
	return (first[0] - origin[0]) * (second[1] - origin[1]) - (first[1] - origin[1]) * (second[0] - origin[0])


def get_convex_hull(points: list[Point2D]) -> list[Point2D]:
	"""Monotone-chain convex hull, counter-clockwise."""
	ordered = sorted(set(points))
	lower: list[Point2D] = []
	upper: list[Point2D] = []
	for chain, sequence in ((lower, ordered), (upper, reversed(ordered))):
		for point in sequence:
			while len(chain) >= 2 and _turn(chain[-2], chain[-1], point) <= 0:
				chain.pop()
			chain.append(point)
	return lower[:-1] + upper[:-1]


def get_rectangle(points: list[Point2D], angle: float) -> tuple[float, float]:
	"""Sides of the enclosing rectangle whose first side runs at angle (radians)."""
	along = [x * math.cos(angle) + y * math.sin(angle) for x, y in points]
	across = [y * math.cos(angle) - x * math.sin(angle) for x, y in points]
	return max(along) - min(along), max(across) - min(across)


def get_minimum_rectangle(points: list[Point2D], angles: list[float] | None = None) -> tuple[float, float]:
	"""Long and short side of the smallest-area rectangle among the angles; default: every hull-edge angle."""
	hull = get_convex_hull(points)
	if angles is None:
		edges = zip(hull, hull[1:] + hull[:1], strict=True)
		angles = [math.atan2(end[1] - start[1], end[0] - start[0]) for start, end in edges]
	sides = min((get_rectangle(hull, angle) for angle in angles), key=lambda pair: pair[0] * pair[1])
	return max(sides), min(sides)


def _plane_axes(normal: Vector) -> tuple[Vector, Vector]:
	helper = min(((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), key=lambda axis: abs(dot(axis, normal)))
	first = cross(normal, helper)
	first = tuple(value / math.sqrt(dot(first, first)) for value in first)
	return first, cross(normal, first)


@dataclass(frozen=True)
class Blank:
	length: float
	width: float
	source: str


def estimate_blank(
	planes: list[PlaneFace], bend_groups: list[list[CylinderFace]], thickness: float
) -> Blank | None:
	"""Developed-outline rectangle aligned to a bend axis (smallest of those candidates), or the smallest
	enclosing rectangle when there are no bends; None if the sheet cannot unfold."""
	pattern = unfold_sheet(planes, bend_groups, thickness)
	if pattern is None:
		return None
	first, second = _plane_axes(max(planes, key=lambda plane: plane.area).normal)
	points = [(dot(point, first), dot(point, second)) for point in pattern.points]
	unfold = f"STEP: mid-plane unfold with K-factor {K_FACTOR}"
	if not pattern.bend_axes:
		return Blank(*get_minimum_rectangle(points), f"{unfold}; no bends: smallest enclosing rectangle")
	angles = [math.atan2(dot(axis, second), dot(axis, first)) for axis in pattern.bend_axes]
	return Blank(
		*get_minimum_rectangle(points, angles),
		f"{unfold}; rectangle aligned to a bend axis, smallest of the candidates",
	)


def estimate_cut_length(
	solid: SolidFacts, planes: list[PlaneFace], bend_groups: list[list[CylinderFace]], thickness: float
) -> float:
	"""Edge-wall area (all faces except sheet faces and bend surfaces) divided by thickness."""
	bend_area = sum(cylinder.area for group in bend_groups for cylinder in group)
	return (solid.area_mm2 - sum(plane.area for plane in planes) - bend_area) / thickness


def estimate_flat_features(
	solid: SolidFacts, planes: list[PlaneFace], bend_groups: list[list[CylinderFace]], thickness: float
) -> dict[str, Derived] | None:
	"""Cut length, flat area and blank size keyed by SheetFeatures field, or None if the sheet cannot unfold."""
	blank = estimate_blank(planes, bend_groups, thickness)
	if blank is None:
		return None
	return {
		"cut_length_mm": Derived(
			round(estimate_cut_length(solid, planes, bend_groups, thickness), 1),
			"estimated",
			"STEP: edge-wall area ÷ thickness",
		),
		"flat_area_mm2": Derived(
			round(solid.volume_mm3 / thickness, 1), "estimated", "STEP: volume ÷ thickness"
		),
		"blank_length_mm": Derived(round(blank.length, 2), "estimated", blank.source),
		"blank_width_mm": Derived(round(blank.width, 2), "estimated", blank.source),
	}
