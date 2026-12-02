import io
from pathlib import Path

import pypdfium2

from cad_quote.engine.preview.checks import PreviewError, get_checked_path

POINTS_PER_INCH = 72
MIN_SCALE, MAX_SCALE = 0.25, 4.0
MAX_PIXELS = 25_000_000


def open_pdf(path: Path) -> pypdfium2.PdfDocument:
	"""Open a size-checked PDF; unreadable files raise PreviewError."""
	path = get_checked_path(path)
	try:
		return pypdfium2.PdfDocument(path)
	except pypdfium2.PdfiumError as error:
		raise PreviewError(f"{path.name}: cannot read PDF ({error})") from error


def get_pdf_page_count(path: Path) -> int:
	document = open_pdf(path)
	try:
		return len(document)
	finally:
		document.close()


def pdf_page_to_png(path: Path, page: int = 0, scale: float = 1.0) -> bytes:
	"""One page as PNG bytes at scale x 72 dpi; page is zero-based."""
	if not MIN_SCALE <= scale <= MAX_SCALE:
		raise PreviewError(f"scale must be between {MIN_SCALE} and {MAX_SCALE}, got {scale}")
	document = open_pdf(path)
	try:
		if not 0 <= page < len(document):
			raise PreviewError(f"{Path(path).name}: no page {page + 1} of {len(document)}")
		return render_page(document[page], scale)
	finally:
		document.close()


def render_page(pdf_page, scale: float) -> bytes:
	width, height = pdf_page.get_size()
	if width * height * scale * scale > MAX_PIXELS:
		raise PreviewError(f"page of {width:.0f} x {height:.0f} pt is too large at scale {scale}")
	image = pdf_page.render(scale=scale).to_pil()
	buffer = io.BytesIO()
	image.save(buffer, format="PNG", optimize=True)
	return buffer.getvalue()
