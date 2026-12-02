"""Workbook inputs and roll-ups for the CA147 assemblies (docs/cost-audit.md)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class GoldenPart:
	thickness: float
	flat_length: float
	flat_width: float
	net_weight_g: float
	cut_length_mm: float
	pierces: int
	bends: int
	part_cost: float


PARTS = {
	"040-003": GoldenPart(1.6, 341.7, 176.2, 498.19, 988, 1, 4, 466.25),
	"040-009": GoldenPart(1.6, 108.6, 34.0, 45.94, 347, 3, 1, 251.19),
	"040-008": GoldenPart(1.6, 103.3, 34.0, 43.38, 336, 3, 1, 250.30),
	"040-007": GoldenPart(1.2, 60.0, 28.0, 16.05, 171, 1, 1, 234.61),
	"030-003": GoldenPart(1.6, 273.2, 119.4, 420.16, 850, 3, 4, 404.71),
	"030-005": GoldenPart(1.6, 108.6, 34.0, 45.94, 347, 3, 1, 251.19),
	"030-006": GoldenPart(1.6, 103.3, 34.0, 43.38, 336, 3, 1, 250.30),
}

ASSEMBLIES = {
	"041": {"weld_mm": 320, "unit_price": 2459.12, "quoted": 2460},
	"031": {"weld_mm": 136, "unit_price": 1726.98, "quoted": 1730},
}


def short_part_number(part_number: str) -> str:
	"""Map CA147-180-040-003 to 040-003."""
	return "-".join(part_number.split("-")[-2:])
