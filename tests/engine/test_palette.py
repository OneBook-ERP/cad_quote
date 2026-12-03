import io

import pytest
from PIL import Image

from cad_quote.engine.preview.checks import PreviewError
from cad_quote.engine.preview.palette import to_palette_png
from cad_quote.engine.preview.pdf_png import render_pdf_page


def test_drawing_sheet_shrinks_and_keeps_its_size(pdf_path):
	original = render_pdf_page(pdf_path("031"), 0, 2.0)
	reduced = to_palette_png(original, 32)
	assert len(reduced) < len(original) / 2
	before, after = Image.open(io.BytesIO(original)), Image.open(io.BytesIO(reduced))
	assert after.size == before.size
	assert after.mode == "P"
	assert len(after.getcolors(256)) <= 32


def test_unreadable_png_raises_preview_error():
	with pytest.raises(PreviewError, match="cannot read PNG"):
		to_palette_png(b"not a png")
