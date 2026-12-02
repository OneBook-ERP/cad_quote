import hashlib
from collections import defaultdict
from itertools import combinations

from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer

from cad_quote.engine.models import Derived, SolidFacts

WELD_EDGE_MIN_THICKNESS_FACTOR = 3.0
CONTACT_TOLERANCE_MM = 0.01  # closes STEP rounding gaps; far below any sheet thickness


def fingerprint(solid: SolidFacts) -> str:
	"""Placement-independent hash of volume, area and face counts (rounded to 0.5).

	Chirality-blind by design: mirror/hand parts hash equal. Callers must surface a
	"confirm not mirror/hand" review flag before sharing setup between duplicates.
	"""
	key = (
		round(solid.volume_mm3 * 2),
		round(solid.area_mm2 * 2),
		solid.planar_faces,
		solid.cylindrical_faces,
	)
	return hashlib.sha1(repr(key).encode()).hexdigest()[:16]


def find_duplicate_groups(fingerprints: dict[str, str]) -> list[list[str]]:
	"""Part numbers sharing a fingerprint, groups of two or more, sorted."""
	groups = defaultdict(list)
	for part_number, digest in fingerprints.items():
		groups[digest].append(part_number)
	return sorted(sorted(members) for members in groups.values() if len(members) > 1)


def get_contact_edge_lengths(first: SolidFacts, second: SolidFacts) -> list[float]:
	"""Lengths of the edges where two solids touch or intersect."""
	section = BRepAlgoAPI_Section(first.shape, second.shape, False)
	section.SetFuzzyValue(CONTACT_TOLERANCE_MM)
	section.Build()
	lengths = []
	explorer = TopExp_Explorer(section.Shape(), TopAbs_EDGE)
	while explorer.More():
		properties = GProp_GProps()
		BRepGProp.LinearProperties_s(explorer.Current(), properties)
		lengths.append(properties.Mass())
		explorer.Next()
	return lengths


def estimate_weld_length(solids: dict[str, SolidFacts], thickness_mm: dict[str, float]) -> Derived:
	"""Sum of contact edges longer than 3x the thinner part's thickness.

	Upper bound: the whole outline of each contact patch is summed, both sides.
	The 3x filter is sensitivity-prone on short tab edges: in CA147 031 the 4.7 mm
	edges fall under a 4.8 mm threshold and are dropped, while in 041 the 003/007 pair
	(1.2 mm thinner part, 3.6 mm threshold) keeps them, about 28 mm of the 462.2 mm total.
	"""
	total = 0.0
	for (first, first_solid), (second, second_solid) in combinations(sorted(solids.items()), 2):
		threshold = WELD_EDGE_MIN_THICKNESS_FACTOR * min(thickness_mm[first], thickness_mm[second])
		lengths = get_contact_edge_lengths(first_solid, second_solid)
		total += sum(length for length in lengths if length > threshold)
	return Derived(
		round(total, 1),
		"estimated",
		"STEP: contact edges between touching parts longer than 3x thickness",
	)
