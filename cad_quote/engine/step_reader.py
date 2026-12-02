from pathlib import Path
from typing import Any

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from cad_quote.engine.models import MatchResult, SolidFacts


class StepReadError(ValueError):
	"""The STEP file is missing, unreadable or holds no solids."""


def get_sub_shapes(shape: Any, kind: Any) -> list[Any]:
	"""Every sub-shape of one topological kind, in exploration order."""
	explorer = TopExp_Explorer(shape, kind)
	found = []
	while explorer.More():
		found.append(explorer.Current())
		explorer.Next()
	return found


def _count_faces(shape: Any) -> tuple[int, int]:
	surface_types = [
		BRepAdaptor_Surface(TopoDS.Face(face)).GetType() for face in get_sub_shapes(shape, TopAbs_FACE)
	]
	return surface_types.count(GeomAbs_Plane), surface_types.count(GeomAbs_Cylinder)


def _bounding_box(shape: Any) -> tuple[float, float, float]:
	box = Bnd_Box()
	BRepBndLib.AddOptimal_s(shape, box, False, False)
	low, high = box.CornerMin(), box.CornerMax()
	sizes = (high.X() - low.X(), high.Y() - low.Y(), high.Z() - low.Z())
	return tuple(sorted(sizes, reverse=True))


def solid_facts_from_shape(shape: Any, index: int = 0) -> SolidFacts:
	"""Measure volume, area, bounding box and face counts of one shape."""
	volume, area = GProp_GProps(), GProp_GProps()
	BRepGProp.VolumeProperties_s(shape, volume)
	BRepGProp.SurfaceProperties_s(shape, area)
	planar, cylindrical = _count_faces(shape)
	return SolidFacts(
		index=index,
		volume_mm3=volume.Mass(),
		area_mm2=area.Mass(),
		bbox_mm=_bounding_box(shape),
		planar_faces=planar,
		cylindrical_faces=cylindrical,
		shape=shape,
	)


def read_step(path: Path) -> list[SolidFacts]:
	"""Read every solid of a STEP file; raise StepReadError when none can be read."""
	path = Path(path)
	if not path.is_file():
		raise StepReadError(f"STEP file not found: {path}")
	reader = STEPControl_Reader()
	if reader.ReadFile(str(path)) != IFSelect_RetDone:
		raise StepReadError(f"Cannot read STEP file: {path}")
	reader.TransferRoots()
	solids = get_sub_shapes(reader.OneShape(), TopAbs_SOLID)
	if not solids:
		raise StepReadError(f"No solids found in STEP file: {path}")
	return [solid_facts_from_shape(solid, index) for index, solid in enumerate(solids)]


def _mass_candidates(
	solids: list[SolidFacts], weights: dict[str, float | None], density_g_cc: float, tolerance: float
) -> list[tuple[float, str, int]]:
	candidates = []
	for part, weight in weights.items():
		if not weight:
			continue
		for solid in solids:
			mass_g = solid.volume_mm3 * density_g_cc / 1000
			error = abs(mass_g - weight) / weight
			if error <= tolerance:
				candidates.append((error, part, solid.index))
	return sorted(candidates)


def match_solids_to_bom(
	solids: list[SolidFacts],
	net_weights_g: dict[str, float | None],
	density_g_cc: float = 8.0,
	tolerance: float = 0.02,
) -> MatchResult:
	"""Match solids to parts by mass; a lone unknown-weight pair matches by elimination."""
	by_index = {solid.index: solid for solid in solids}
	matched: dict[str, SolidFacts] = {}
	used: set[int] = set()
	for _, part, index in _mass_candidates(solids, net_weights_g, density_g_cc, tolerance):
		if part not in matched and index not in used:
			matched[part] = by_index[index]
			used.add(index)
	free_parts = [part for part in net_weights_g if part not in matched]
	free_solids = [solid.index for solid in solids if solid.index not in used]
	by_elimination: list[str] = []
	if len(free_parts) == 1 and len(free_solids) == 1 and net_weights_g[free_parts[0]] is None:
		by_elimination = free_parts
		matched[free_parts[0]] = by_index[free_solids[0]]
		free_parts, free_solids = [], []
	return MatchResult(matched, free_solids, free_parts, by_elimination)
