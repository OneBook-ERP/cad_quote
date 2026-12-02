from dataclasses import dataclass, field
from typing import Literal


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
