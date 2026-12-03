from collections.abc import Callable
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "ca147"
ASSEMBLIES = ("031", "041")


def _fixture_path(extension: str) -> Callable[[str], Path]:
	return lambda assembly: FIXTURES_DIR / f"CA147-180-{assembly}-000B.{extension}"


@pytest.fixture
def fixtures_dir() -> Path:
	return FIXTURES_DIR


@pytest.fixture
def pdf_path() -> Callable[[str], Path]:
	return _fixture_path("PDF")


@pytest.fixture
def step_path() -> Callable[[str], Path]:
	return _fixture_path("STEP")


@pytest.fixture
def dxf_path() -> Callable[[str], Path]:
	return _fixture_path("DXF")


def _matched_solids(assembly: str) -> dict:
	from cad_quote.engine.drawing_pdf import parse_drawing_pdf
	from cad_quote.engine.step_reader import match_solids_to_bom, read_step

	facts = parse_drawing_pdf(FIXTURES_DIR / f"CA147-180-{assembly}-000B.PDF")
	weights = {
		row.part_number: facts.part_sheets[row.part_number].net_weight_g
		if row.part_number in facts.part_sheets
		else None
		for row in facts.bom
	}
	result = match_solids_to_bom(read_step(FIXTURES_DIR / f"CA147-180-{assembly}-000B.STEP"), weights)
	assert result.unmatched_parts == [], result
	return result.matched


@pytest.fixture(scope="session")
def ca147_solids() -> dict:
	"""STEP solids of every CA147 child part, keyed by full part number."""
	from tests.engine.golden import PARTS, short_part_number

	solids = {}
	for assembly in ASSEMBLIES:
		solids.update(_matched_solids(assembly))
	assert {short_part_number(part) for part in solids} == set(PARTS)
	return solids


@pytest.fixture(scope="session")
def ca147_features(ca147_solids) -> dict:
	"""Sheet features of every CA147 child part, keyed by full part number."""
	from cad_quote.engine.sheet_metal import analyze_sheet_metal

	return {part: analyze_sheet_metal(solid) for part, solid in ca147_solids.items()}


@pytest.fixture(scope="session")
def ca147_analyses() -> dict:
	"""Pipeline analyses of both CA147 assemblies, keyed by base name."""
	from cad_quote.engine.pipeline import analyze_assembly, group_by_assembly

	groups = group_by_assembly(FIXTURES_DIR.iterdir())
	return {name: analyze_assembly(files) for name, files in groups.items()}
