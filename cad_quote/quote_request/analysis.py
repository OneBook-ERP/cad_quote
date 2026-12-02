from dataclasses import replace
from pathlib import Path

from cad_quote.engine.drawing_pdf import DrawingParseError
from cad_quote.engine.models import AssemblyAnalysis, AssemblyFiles, RateCard
from cad_quote.engine.pipeline import analyze_assembly, group_by_assembly
from cad_quote.engine.step_reader import StepReadError

FILE_KINDS = ("pdf", "step", "dxf")
EXPECTED_ERRORS = (DrawingParseError, StepReadError, ValueError)


def get_assembly_files(paths: dict[str, Path]) -> dict[str, AssemblyFiles]:
	"""Group files by staged name (assembly key + extension), pointing each group at the files on disk.

	Staged names decide grouping because Frappe may rename the stored copy.
	"""
	groups = group_by_assembly(Path(name) for name in paths)
	if not groups:
		raise ValueError("no PDF, STEP or DXF files attached")
	return {
		base_name: replace(
			files, **{kind: paths[getattr(files, kind).name] for kind in FILE_KINDS if getattr(files, kind)}
		)
		for base_name, files in groups.items()
	}


def analyze_files(files: dict[str, AssemblyFiles], card: RateCard) -> dict[str, AssemblyAnalysis]:
	"""Analyse each assembly, keyed by drawing number; an unreadable file raises ValueError naming it."""
	analyses = {}
	for base_name, assembly_files in files.items():
		try:
			analysis = analyze_assembly(assembly_files, card)
		except EXPECTED_ERRORS as error:
			message = str(error) if str(error).startswith(base_name) else f"{base_name}: {error}"
			raise ValueError(message) from error
		drawing_number = analysis.drawing.drawing_number
		if drawing_number in analyses:
			raise ValueError(f"{base_name}: drawing {drawing_number} is attached twice")
		analyses[drawing_number] = analysis
	return analyses
