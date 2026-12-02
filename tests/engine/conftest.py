from collections.abc import Callable
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "ca147"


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
