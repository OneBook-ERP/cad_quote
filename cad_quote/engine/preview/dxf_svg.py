from pathlib import Path

import ezdxf
from ezdxf.addons.drawing import Frontend, RenderContext, config, layout, svg

from cad_quote.engine.preview.checks import MEGABYTE, PreviewError, get_checked_path

DEFAULT_MAX_BYTES = 20 * MEGABYTE
DEFAULT_MAX_ENTITIES = 200_000
DEFAULT_MAX_SVG_BYTES = 10 * MEGABYTE
BLACK_ON_WHITE = config.Configuration(
	background_policy=config.BackgroundPolicy.WHITE, color_policy=config.ColorPolicy.BLACK
)


def read_dxf_document(path: Path, max_entities: int):
	"""Parse a DXF; unreadable files and files above max_entities raise PreviewError."""
	try:
		document = ezdxf.readfile(path)
	except (OSError, UnicodeDecodeError, ezdxf.DXFError) as error:
		raise PreviewError(f"{path.name}: cannot read DXF ({error})") from error
	if len(document.entitydb) > max_entities:
		raise PreviewError(f"{path.name}: more than {max_entities} entities; too large to preview")
	return document


def dxf_to_svg(
	path: Path,
	max_bytes: int = DEFAULT_MAX_BYTES,
	max_entities: int = DEFAULT_MAX_ENTITIES,
	max_svg_bytes: int = DEFAULT_MAX_SVG_BYTES,
) -> str:
	"""Model space drawn black on white as an SVG document, page sized to the drawing in mm."""
	path = get_checked_path(path, max_bytes)
	document = read_dxf_document(path, max_entities)
	if not len(document.modelspace()):
		raise PreviewError(f"{path.name}: model space is empty; nothing to draw")
	backend = svg.SVGBackend()
	try:
		Frontend(RenderContext(document), backend, config=BLACK_ON_WHITE).draw_layout(document.modelspace())
		text = backend.get_string(layout.Page(0, 0, layout.Units.mm, margins=layout.Margins.all(2)))
	except Exception as error:
		raise PreviewError(f"{path.name}: cannot draw DXF ({error})") from error
	if len(text) > max_svg_bytes:
		raise PreviewError(f"{path.name}: drawing is too large to preview")
	return text
