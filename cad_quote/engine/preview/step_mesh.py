import math
from pathlib import Path
from typing import Any

from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from cad_quote.engine.preview.checks import Deadline, PreviewError, get_checked_path
from cad_quote.engine.preview.sandbox import run_in_sandbox
from cad_quote.engine.step_reader import StepReadError, get_sub_shapes, read_step

DEFAULT_MAX_TRIANGLES = 300_000
DEFAULT_MAX_SECONDS = 20.0
ANGULAR_DEFLECTION = 0.35
DEFLECTION_PER_DIAGONAL = 0.001
MIN_DEFLECTION_MM, MAX_DEFLECTION_MM = 0.02, 2.0
DECIMALS = 2


class MeshBuilder:
	"""Vertices and triangle indices of one solid, in model coordinates (mm)."""

	def __init__(self):
		self.vertices: list[float] = []
		self.indices: list[int] = []

	def add_face(self, face: Any):
		location = TopLoc_Location()
		triangulation = BRep_Tool.Triangulation_s(face, location)
		if triangulation is None:
			return
		offset = len(self.vertices) // 3
		transform = location.Transformation()
		for node in range(1, triangulation.NbNodes() + 1):
			point = triangulation.Node(node).Transformed(transform)
			self.vertices += [round(point.X(), DECIMALS), round(point.Y(), DECIMALS), round(point.Z(), DECIMALS)]
		is_reversed = face.Orientation() == TopAbs_REVERSED
		for triangle in range(1, triangulation.NbTriangles() + 1):
			first, second, third = triangulation.Triangle(triangle).Get()
			if is_reversed:
				second, third = third, second
			self.indices += [first - 1 + offset, second - 1 + offset, third - 1 + offset]

	@property
	def triangle_count(self) -> int:
		return len(self.indices) // 3


def get_bounding_box(solids: list[dict]) -> dict:
	"""Min and max corner over every vertex."""
	low, high = [math.inf] * 3, [-math.inf] * 3
	for solid in solids:
		vertices = solid["vertices"]
		for axis in range(3):
			values = vertices[axis::3]
			if values:
				low[axis], high[axis] = min(low[axis], *values), max(high[axis], *values)
	return {"min": low, "max": high}


def get_deflection(solids: list[Any]) -> float:
	"""Linear deflection in mm from the size of the largest solid."""
	diagonal = max(math.hypot(*solid.bbox_mm) for solid in solids)
	return min(MAX_DEFLECTION_MM, max(MIN_DEFLECTION_MM, diagonal * DEFLECTION_PER_DIAGONAL))


def mesh_solid(shape: Any, deflection: float) -> MeshBuilder:
	BRepMesh_IncrementalMesh(shape, deflection, False, ANGULAR_DEFLECTION, True)
	builder = MeshBuilder()
	for face in get_sub_shapes(shape, TopAbs_FACE):
		builder.add_face(TopoDS.Face(face))
	return builder


def build_step_mesh(
	path: Path, max_triangles: int = DEFAULT_MAX_TRIANGLES, max_seconds: float = DEFAULT_MAX_SECONDS
) -> dict:
	"""In-process meshing; call it only inside the sandbox (or from tests)."""
	path = get_checked_path(path)
	deadline = Deadline(path.name, max_seconds)
	try:
		facts = read_step(path)
	except StepReadError as error:
		raise PreviewError(f"{path.name}: cannot read STEP ({error})") from error
	deflection = get_deflection(facts)
	solids, triangles = [], 0
	for solid in facts:
		deadline.check()
		builder = mesh_solid(solid.shape, deflection)
		triangles += builder.triangle_count
		if triangles > max_triangles:
			raise PreviewError(f"{path.name}: more than {max_triangles} triangles; too large to preview")
		solids.append({"index": solid.index, "vertices": builder.vertices, "indices": builder.indices})
	deadline.check()
	return {
		"solids": solids,
		"bbox": get_bounding_box(solids),
		"triangles": triangles,
		"deflection_mm": round(deflection, 3),
	}


def step_to_mesh(
	path: Path, max_triangles: int = DEFAULT_MAX_TRIANGLES, max_seconds: float = DEFAULT_MAX_SECONDS
) -> dict:
	"""Triangle mesh per STEP solid, indexed as read_step indexes solids, with the overall bounding box; sandboxed."""
	options = {"max_triangles": max_triangles, "max_seconds": max_seconds}
	return run_in_sandbox("step_mesh", get_checked_path(path), options)
