from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal


@dataclass(frozen=True)
class Derived:
	"""A computed number with its provenance."""

	value: float
	confidence: Literal["measured", "estimated", "manual"]
	source: str


@dataclass(frozen=True)
class Flag:
	"""A review note raised while building a quote."""

	code: str
	severity: Literal["info", "warn", "error"]
	message: str
	part_number: str | None = None


@dataclass(frozen=True)
class BomRow:
	item_no: int
	part_number: str
	revision: str
	description: str
	supply: str
	material: str
	surface_treatment: str
	thickness_mm: float
	width_mm: float
	length_mm: float
	quantity: int


@dataclass(frozen=True)
class RevisionEntry:
	dcr_no: str | None
	revision: str
	date: str
	comment: str


@dataclass(frozen=True)
class PartSheet:
	part_number: str
	net_weight_g: float
	finished_size: tuple[float, float, float] | None
	surface_area_mm2: float | None


@dataclass(frozen=True)
class DrawingFacts:
	drawing_number: str
	revision: str
	description: str
	assembly_weight_g: float | None
	bom: list[BomRow] = field(default_factory=list)
	revisions: list[RevisionEntry] = field(default_factory=list)
	part_sheets: dict[str, PartSheet] = field(default_factory=dict)


@dataclass(frozen=True)
class SolidFacts:
	"""Geometry measured from one STEP solid."""

	index: int
	volume_mm3: float
	area_mm2: float
	bbox_mm: tuple[float, float, float]
	planar_faces: int
	cylindrical_faces: int
	shape: Any = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class MatchResult:
	"""Outcome of matching STEP solids to BOM part numbers."""

	matched: dict[str, SolidFacts] = field(default_factory=dict)
	unmatched_solids: list[int] = field(default_factory=list)
	unmatched_parts: list[str] = field(default_factory=list)
	by_elimination: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SheetFeatures:
	"""Sheet-metal inputs derived from one solid; unsupported_reason set means no price inputs."""

	thickness_mm: Derived | None = None
	bends: Derived | None = None
	pierces: Derived | None = None
	cut_length_mm: Derived | None = None
	flat_area_mm2: Derived | None = None
	blank_length_mm: Derived | None = None
	blank_width_mm: Derived | None = None
	unsupported_reason: str | None = None


@dataclass(frozen=True)
class DxfFacts:
	"""What a DXF yields: cut data only when it is a true flat pattern."""

	is_flat_pattern: bool
	cut_length_mm: Derived | None
	pierces: int | None
	bbox_mm: tuple[float, float] | None
	reason: str


NON_NEGATIVE_RATE_FIELDS = (
	"material_rate", "scrap_rate", "blank_margin_mm", "laser_rate_thick", "laser_rate_thin",
	"pierce_charge", "bend_charge", "deburr_charge", "setup_charge", "weld_rate_per_mm",
	"pickling_charge", "packing_pct", "overhead_pct", "profit_pct",
)


@dataclass(frozen=True)
class RateCard:
	"""Shop rates and markups; defaults are the CA147 workbook rates for the one material they price."""

	material: str = "SS304"
	material_rate: float = 260.0
	scrap_rate: float = 110.0
	density_g_cc: float = 7.93
	blank_margin_mm: float = 10.0
	laser_rate_thick: float = 15.0
	laser_rate_thin: float = 12.0
	thick_threshold_mm: float = 1.5
	pierce_charge: float = 2.0
	bend_charge: float = 15.0
	deburr_charge: float = 10.0
	setup_charge: float = 200.0
	weld_rate_per_mm: float = 1.2
	pickling_charge: float = 150.0
	packing_pct: float = 0.03
	overhead_pct: float = 0.10
	profit_pct: float = 0.25
	profit_basis: Literal["on_cost", "on_price"] = "on_cost"
	round_to: float = 5.0

	def __post_init__(self):
		for name in NON_NEGATIVE_RATE_FIELDS:
			if getattr(self, name) < 0:
				raise ValueError(f"{name} must not be negative")
		for name in ("density_g_cc", "thick_threshold_mm", "round_to"):
			if getattr(self, name) <= 0:
				raise ValueError(f"{name} must be positive")
		if self.profit_basis not in ("on_cost", "on_price"):
			raise ValueError(f"unknown profit_basis {self.profit_basis!r}")
		if self.profit_basis == "on_price" and self.profit_pct >= 1:
			raise ValueError("profit_pct must be below 1 when profit_basis is on_price")


@dataclass(frozen=True)
class PartInput:
	part_number: str
	thickness_mm: float
	blank_length_mm: float
	blank_width_mm: float
	net_weight_g: float
	cut_length_mm: float
	pierces: int
	bends: int
	geometry_hash: str | None = None

	def __post_init__(self):
		if not self.part_number:
			raise ValueError("part_number must not be empty")
		for name in ("thickness_mm", "blank_length_mm", "blank_width_mm", "net_weight_g"):
			if getattr(self, name) <= 0:
				raise ValueError(f"{self.part_number}: {name} must be positive")
		if self.cut_length_mm < 0:
			raise ValueError(f"{self.part_number}: cut_length_mm must not be negative")
		for name in ("pierces", "bends"):
			value = getattr(self, name)
			if not isinstance(value, int) or isinstance(value, bool) or value < 0:
				raise ValueError(f"{self.part_number}: {name} must be a non-negative integer")


@dataclass(frozen=True)
class PartCost:
	part_number: str
	material: float
	laser: float
	bending: float
	deburr: float
	setup: float
	total: float


@dataclass(frozen=True)
class AssemblyPrice:
	assembly: str
	quantity: int
	parts: list[PartCost]
	child_total: float
	weld: float
	pickling: float
	factory_cost: float
	packing: float
	overhead: float
	profit: float
	unit_price: float
	quoted_unit_price: float


@dataclass(frozen=True)
class AssemblyFiles:
	"""The customer files sharing one assembly base name."""

	base_name: str
	pdf: Path | None = None
	step: Path | None = None
	dxf: Path | None = None


@dataclass(frozen=True)
class AssemblyAnalysis:
	"""Pricing inputs of one assembly with the review flags raised while deriving them.

	weld_length is None when there is no STEP to estimate it from.
	"""

	drawing: DrawingFacts
	parts: list[PartInput]
	part_features: dict[str, SheetFeatures]
	weld_length: Derived | None
	duplicate_groups: list[list[str]]
	flags: list[Flag]
	dxf: DxfFacts | None = None

	@property
	def error_flags(self) -> list[Flag]:
		return [flag for flag in self.flags if flag.severity == "error"]

	@property
	def has_errors(self) -> bool:
		return bool(self.error_flags)
