import math
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import ezdxf
from ezdxf import bbox as dxf_bbox
from ezdxf import units as dxf_units
from ezdxf.path import make_path

from cad_quote.engine.models import Derived, DxfFacts

TOLERANCE_MM = 0.01
FORBIDDEN_TYPES = {"DIMENSION", "MTEXT", "TEXT", "INSERT"}
CURVE_TYPES = {"LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE"}


class DxfReadError(ValueError):
	"""The DXF file is missing or corrupt."""


@dataclass
class Piece:
	"""One entity reduced to its endpoints and length."""

	entity: object
	start: tuple[float, float]
	end: tuple[float, float]
	length: float
	is_closed: bool


@dataclass
class Loop:
	pieces: list[Piece]

	@property
	def length(self) -> float:
		return sum(piece.length for piece in self.pieces)

	@property
	def extents(self) -> tuple[float, float, float, float]:
		box = dxf_bbox.extents([piece.entity for piece in self.pieces])
		return box.extmin.x, box.extmin.y, box.extmax.x, box.extmax.y

	@property
	def area(self) -> float:
		min_x, min_y, max_x, max_y = self.extents
		return (max_x - min_x) * (max_y - min_y)


def _make_piece(entity) -> Piece:
	kind = entity.dxftype()
	if kind == "CIRCLE":
		center = entity.dxf.center
		start = (center.x + entity.dxf.radius, center.y)
		return Piece(entity, start, start, 2 * math.pi * entity.dxf.radius, True)
	if kind == "LINE":
		start, end = entity.dxf.start, entity.dxf.end
		return Piece(entity, (start.x, start.y), (end.x, end.y), start.distance(end), False)
	if kind == "ARC":
		span = math.radians((entity.dxf.end_angle - entity.dxf.start_angle) % 360)
		start, end = entity.start_point, entity.end_point
		return Piece(entity, (start.x, start.y), (end.x, end.y), entity.dxf.radius * span, False)
	path = make_path(entity)
	points = list(path.flattening(TOLERANCE_MM))
	length = sum(a.distance(b) for a, b in pairwise(points))
	return Piece(entity, (path.start.x, path.start.y), (path.end.x, path.end.y), length, path.is_closed)


def _is_near(first: tuple[float, float], second: tuple[float, float]) -> bool:
	return math.dist(first, second) <= TOLERANCE_MM


def _find_next(pieces: list[Piece], end: tuple[float, float]) -> Piece | None:
	for piece in pieces:
		if _is_near(piece.start, end):
			return piece
		if _is_near(piece.end, end):
			piece.start, piece.end = piece.end, piece.start
			return piece
	return None


def chain_loops(pieces: list[Piece]) -> tuple[list[Loop], int]:
	"""Chain pieces into closed loops. Returns loops and the count of open pieces."""
	remaining = list(pieces)
	loops: list[Loop] = []
	while remaining:
		first = remaining.pop(0)
		chain = [first]
		while not first.is_closed and not _is_near(first.start, chain[-1].end):
			following = _find_next(remaining, chain[-1].end)
			if following is None:
				return loops, len(chain) + len(remaining)
			remaining.remove(following)
			chain.append(following)
		loops.append(Loop(chain))
	return loops, 0


def _contains(outer: Loop, inner: Loop) -> bool:
	outer_box, inner_box = outer.extents, inner.extents
	return (
		inner_box[0] >= outer_box[0] - TOLERANCE_MM
		and inner_box[1] >= outer_box[1] - TOLERANCE_MM
		and inner_box[2] <= outer_box[2] + TOLERANCE_MM
		and inner_box[3] <= outer_box[3] + TOLERANCE_MM
	)


def _outline_segments(loop: Loop) -> list[tuple]:
	segments = []
	for piece in loop.pieces:
		points = list(make_path(piece.entity).flattening(TOLERANCE_MM))
		segments.extend(pairwise(points))
	return segments


def _is_point_inside(point: tuple[float, float], outer: Loop) -> bool:
	"""Even-odd ray casting against the flattened outer loop."""
	x, y = point
	inside = False
	for start, end in _outline_segments(outer):
		if (start.y > y) != (end.y > y):
			crossing_x = start.x + (y - start.y) * (end.x - start.x) / (end.y - start.y)
			inside = inside != (x < crossing_x)
	return inside


def _is_duplicate(first: Loop, second: Loop) -> bool:
	same_box = all(abs(a - b) <= TOLERANCE_MM for a, b in zip(first.extents, second.extents, strict=True))
	return same_box and abs(first.length - second.length) <= TOLERANCE_MM


def _has_duplicates(loops: list[Loop]) -> bool:
	return any(_is_duplicate(a, b) for index, a in enumerate(loops) for b in loops[index + 1 :])


def _unit_factor(doc) -> tuple[float, str] | None:
	"""Millimetre factor and a provenance note, or None for unsupported units."""
	if doc.units == dxf_units.InsertUnits.Unitless:
		return 1.0, "assumed mm: DXF is unitless"
	try:
		factor = dxf_units.conversion_factor(doc.units, dxf_units.InsertUnits.Millimeters)
	except TypeError:
		return None
	return factor, f"converted to mm from {dxf_units.decode(doc.units)}"


def _not_flat(reason: str) -> DxfFacts:
	return DxfFacts(False, None, None, None, reason)


def _load(path: Path):
	try:
		return ezdxf.readfile(path)
	except (OSError, ezdxf.DXFError) as error:
		raise DxfReadError(f"Cannot read DXF {path}: {error}") from error


def _disqualifying_types(entities) -> list[str]:
	return sorted({entity.dxftype() for entity in entities if entity.dxftype() not in CURVE_TYPES})


def read_dxf(path: Path) -> DxfFacts:
	"""Return cut facts only if the DXF is a single closed-loop flat pattern."""
	doc = _load(Path(path))
	entities = list(doc.modelspace())
	if not entities:
		return _not_flat("DXF has no entities")
	others = _disqualifying_types(entities)
	if others:
		kind = "drawing" if set(others) & FORBIDDEN_TYPES else "unsupported"
		return _not_flat(f"{kind} entities present ({', '.join(others)}); not a flat pattern")
	loops, open_count = chain_loops([_make_piece(entity) for entity in entities])
	if open_count:
		return _not_flat(f"{open_count} entities form open chains, not closed loops")
	unit = _unit_factor(doc)
	if unit is None:
		return _not_flat(f"unsupported units (INSUNITS={doc.units})")
	return _facts_from_loops(loops, Path(path).name, *unit)


def _facts_from_loops(loops: list[Loop], filename: str, factor: float, unit_note: str) -> DxfFacts:
	outer = max(loops, key=lambda loop: loop.area)
	inner_loops = [loop for loop in loops if loop is not outer]
	if not all(_contains(outer, loop) for loop in inner_loops):
		return _not_flat("loop outside outer boundary")
	if _has_duplicates(loops):
		return _not_flat("duplicate/overlapping loops")
	if not all(_is_point_inside(loop.pieces[0].start, outer) for loop in inner_loops):
		return _not_flat("loop outside outer boundary")
	min_x, min_y, max_x, max_y = outer.extents
	box = tuple(sorted(((max_x - min_x) * factor, (max_y - min_y) * factor), reverse=True))
	source = f"DXF {filename}: sum of {len(loops)} loop perimeters; {unit_note}"
	cut = Derived(sum(loop.length for loop in loops) * factor, "measured", source)
	return DxfFacts(True, cut, len(loops), box, f"single closed outer loop with inner cut-outs ({unit_note})")
