from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter

from cad_quote.engine.drawing_pdf import DrawingParseError, parse_drawing_pdf

COMMENT_041 = "CHUTE LENGTH INCREASED-MAKE NEW"
COMMENT_031 = "LENGTH INCREASED-MAKE NEW"


def _normalised(entries):
	return [(e.dcr_no, e.revision, e.date, " ".join(e.comment.split())) for e in entries]


def test_041_bom(pdf_path):
	facts = parse_drawing_pdf(pdf_path("041"))
	assert facts.drawing_number == "CA147-180-041-000"
	assert facts.revision == "B"
	assert facts.assembly_weight_g == 603.55
	assert {r.part_number: r.revision for r in facts.bom} == {
		"CA147-180-040-003": "B",
		"CA147-180-040-009": "A",
		"CA147-180-040-008": "A",
		"CA147-180-040-007": "A",
	}


def test_031_split_finished_size(pdf_path):
	facts = parse_drawing_pdf(pdf_path("031"))
	row = next(r for r in facts.bom if r.part_number == "CA147-180-030-003")
	assert (row.thickness_mm, row.width_mm, row.length_mm) == (1.6, 119.4, 273.2)
	assert (row.item_no, row.supply, row.material, row.quantity) == (1, "MNF", "SS304", 1)
	assert facts.assembly_weight_g == 509.47
	assert len(facts.bom) == 3


def test_revision_history(pdf_path):
	history_041 = _normalised(parse_drawing_pdf(pdf_path("041")).revisions)
	history_031 = _normalised(parse_drawing_pdf(pdf_path("031")).revisions)
	assert ("CA147CR111", "B", "11/26/2026", COMMENT_041) in history_041
	assert ("CA147CR111", "B", "11/26/2026", COMMENT_031) in history_031
	for history in (history_041, history_031):
		assert (None, "A", "06-08-2025", "INITIAL RELEASE") in history


def test_part_sheet_weights(pdf_path):
	sheets_041 = parse_drawing_pdf(pdf_path("041")).part_sheets
	assert {k: v.net_weight_g for k, v in sheets_041.items()} == {
		"CA147-180-040-007": 16.05,
		"CA147-180-040-008": 43.38,
		"CA147-180-040-009": 45.94,
		"CA147-180-040-003": 498.19,
	}
	assert sheets_041["CA147-180-040-009"].surface_area_mm2 == 7735.71
	assert sheets_041["CA147-180-040-003"].surface_area_mm2 is None
	assert sheets_041["CA147-180-040-007"].finished_size == (1.2, 28.0, 60.0)
	sheets_031 = parse_drawing_pdf(pdf_path("031")).part_sheets
	assert {k: v.net_weight_g for k, v in sheets_031.items()} == {
		"CA147-180-030-003": 420.16,
		"CA147-180-030-005": 45.94,
	}


def test_bom_independent_of_row_order(pdf_path):
	facts_031 = parse_drawing_pdf(pdf_path("031"))
	facts_041 = parse_drawing_pdf(pdf_path("041"))
	by_part = {r.part_number: r for r in facts_031.bom + facts_041.bom}
	assert by_part["CA147-180-030-005"].width_mm == by_part["CA147-180-040-009"].width_mm == 34.0
	assert by_part["CA147-180-030-005"].length_mm == by_part["CA147-180-040-009"].length_mm == 108.6
	assert by_part["CA147-180-030-006"].length_mm == by_part["CA147-180-040-008"].length_mm == 103.3
	assert by_part["CA147-180-040-007"].thickness_mm == 1.2
	assert by_part["CA147-180-040-003"].length_mm == 351.4


def test_page_order_does_not_matter(pdf_path, tmp_path):
	source = pdf_path("041")
	reader = PdfReader(source)
	writer = PdfWriter()
	for page in [reader.pages[0], *reversed(reader.pages[1:])]:
		writer.add_page(page)
	shuffled = tmp_path / "shuffled.pdf"
	with shuffled.open("wb") as handle:
		writer.write(handle)
	assert parse_drawing_pdf(shuffled).part_sheets == parse_drawing_pdf(source).part_sheets


def _write_text_pdf(path: Path, text: str) -> None:
	stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
	objects = [
		b"<< /Type /Catalog /Pages 2 0 R >>",
		b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
		b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
		b"/Resources << /Font << /F1 5 0 R >> >> >>",
		b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
		b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
	]
	body = b"%PDF-1.4\n"
	offsets = []
	for number, content in enumerate(objects, start=1):
		offsets.append(len(body))
		body += b"%d 0 obj\n" % number + content + b"\nendobj\n"
	xref = len(body)
	body += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
	body += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
	body += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
	path.write_bytes(body)


def test_non_drawing_pdf_raises(tmp_path):
	path = tmp_path / "invoice.pdf"
	_write_text_pdf(path, "Invoice 42 total due 100 rupees")
	assert "Invoice 42" in PdfReader(path).pages[0].extract_text()
	with pytest.raises(DrawingParseError):
		parse_drawing_pdf(path)
