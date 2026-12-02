from dataclasses import dataclass, field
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
