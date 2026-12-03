from pathlib import Path

import pdfplumber
import pytest
from pypdf import PdfReader, PdfWriter

from cad_quote.engine import drawing_pdf
from cad_quote.engine.drawing_pdf import DrawingParseError, parse_drawing_pdf
from cad_quote.engine.models import PartSheet, RevisionEntry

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


def test_bom_independent_of_word_order(pdf_path, monkeypatch):
	expected = {n: parse_drawing_pdf(pdf_path(n)) for n in ("031", "041")}
	original = pdfplumber.page.Page.extract_words
	monkeypatch.setattr(
		pdfplumber.page.Page, "extract_words", lambda self, *a, **k: original(self, *a, **k)[::-1]
	)
	for number, facts in expected.items():
		assert parse_drawing_pdf(pdf_path(number)) == facts


def test_same_parts_in_both_drawings(pdf_path):
	by_part = {
		r.part_number: r
		for n in ("031", "041")
		for r in parse_drawing_pdf(pdf_path(n)).bom
	}
	assert by_part["CA147-180-030-005"].length_mm == by_part["CA147-180-040-009"].length_mm == 108.6
	assert by_part["CA147-180-040-007"].thickness_mm == 1.2


def test_page_order_does_not_matter(pdf_path, tmp_path):
	source = pdf_path("041")
	reader = PdfReader(source)
	writer = PdfWriter()
	for page in reversed(reader.pages):
		writer.add_page(page)
	shuffled = tmp_path / "shuffled.pdf"
	with shuffled.open("wb") as handle:
		writer.write(handle)
	assert parse_drawing_pdf(shuffled) == parse_drawing_pdf(source)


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


class _FakePage:
	def __init__(self, words=(), title_text="", page_text=""):
		self._words, self._title_text, self._page_text = list(words), title_text, page_text
		self.height = self.width = 1000

	def extract_words(self):
		return self._words

	def extract_text(self):
		return self._page_text

	def filter(self, _predicate):
		return _FakePage(page_text=self._title_text)


def test_missing_revision_table_raises():
	with pytest.raises(DrawingParseError, match="revision table"):
		drawing_pdf._parse_revisions(_FakePage())


def test_empty_quantity_cell_names_part(pdf_path, monkeypatch):
	original = drawing_pdf._cell_text

	def blank_quantity(words, bounds):
		return "" if bounds[0] > 1100 and original(words, bounds) == "1" else original(words, bounds)

	monkeypatch.setattr(drawing_pdf, "_cell_text", blank_quantity)
	with pytest.raises(DrawingParseError, match=r"CA147-180-040-003.*quantity"):
		parse_drawing_pdf(pdf_path("041"))


def test_missing_description_raises():
	page = _FakePage(title_text="CA147\nB\nCA147-180-041-000", page_text="7-180-041-000")
	with pytest.raises(DrawingParseError, match="title block"):
		drawing_pdf._parse_title_block(page)


def test_title_revision_must_match_revision_table():
	table = [RevisionEntry(None, "A", "06-08-2025", "INITIAL RELEASE")]
	with pytest.raises(DrawingParseError, match="latest table revision"):
		drawing_pdf._check_revision("B", table)


def test_conflicting_duplicate_sheets_raise():
	sheets = [PartSheet("P-1", 10.0, None, None), PartSheet("P-1", 11.0, (1.0, 2.0, 3.0), None)]
	with pytest.raises(DrawingParseError, match="conflicting"):
		drawing_pdf._merge_sheets(sheets)


def test_duplicate_sheets_keep_fuller_one():
	sparse, full = PartSheet("P-1", 10.0, None, None), PartSheet("P-1", 10.0, (1.0, 2.0, 3.0), 5.0)
	assert drawing_pdf._merge_sheets([full, sparse]) == {"P-1": full}
	assert drawing_pdf._merge_sheets([sparse, full]) == {"P-1": full}
