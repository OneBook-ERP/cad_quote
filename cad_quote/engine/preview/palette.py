import io

from PIL import Image

from cad_quote.engine.preview.checks import PreviewError

DEFAULT_COLOURS = 32


def to_palette_png(data: bytes, colours: int = DEFAULT_COLOURS) -> bytes:
	"""Re-encode a PNG with at most `colours` palette colours; line drawings shrink several times."""
	try:
		image = Image.open(io.BytesIO(data)).convert("RGB")
	except (OSError, Image.DecompressionBombError) as error:
		raise PreviewError(f"cannot read PNG ({error})") from error
	quantized = image.quantize(colors=colours, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
	buffer = io.BytesIO()
	quantized.save(buffer, format="PNG", optimize=True)
	return buffer.getvalue()
