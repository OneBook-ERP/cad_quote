from pathlib import Path

import ezdxf
from ezdxf.addons.drawing import Frontend, RenderContext, config, layout, svg

from cad_quote.engine.preview.checks import MEGABYTE, PreviewError, get_checked_path
from cad_quote.engine.preview.sandbox import run_in_sandbox

DEFAULT_MAX_BYTES = 20 * MEGABYTE
DEFAULT_MAX_ENTITIES = 200_000
DEFAULT_MAX_SVG_BYTES = 10 * MEGABYTE
MAX_BLOCK_DEPTH = 16
BLACK_ON_WHITE = config.Configuration(
	background_policy=config.BackgroundPolicy.WHITE,
	color_policy=config.ColorPolicy.BLACK,
	image_policy=config.ImagePolicy.IGNORE,
)


class EntityCounter:
	"""Entities a layout draws once INSERT, MINSERT and DIMENSION blocks are expanded, refused above a limit."""

	def __init__(self, document, name: str, max_entities: int):
		self.document = document
		self.name = name
		self.max_entities = max_entities
		self.block_sizes: dict[str, int] = {}

	def count(self, entities, depth: int = 0) -> int:
		total = 0
		for entity in entities:
			total += 1 + self.count_references(entity, depth)
			if total > self.max_entities:
				raise PreviewError(f"{self.name}: more than {self.max_entities} entities; too large to preview")
		return total

	def count_references(self, entity, depth: int) -> int:
		kind = entity.dxftype()
		if kind == "INSERT":
			return entity.mcount * self.get_block_size(entity.dxf.name, depth) + len(entity.attribs)
		if kind == "DIMENSION" and entity.dxf.hasattr("geometry"):
			return self.get_block_size(entity.dxf.geometry, depth)
		return 0

	def get_block_size(self, name: str, depth: int) -> int:
		if depth >= MAX_BLOCK_DEPTH:
			raise PreviewError(f"{self.name}: blocks nested deeper than {MAX_BLOCK_DEPTH} levels")
		if name not in self.block_sizes:
			block = self.document.blocks.get(name)
			self.block_sizes[name] = self.count(block, depth + 1) if block is not None else 0
		return self.block_sizes[name]


def read_dxf_document(path: Path, max_entities: int):
	"""Parse a DXF; unreadable files and files above max_entities (stored or expanded) raise PreviewError."""
	try:
		document = ezdxf.readfile(path)
	except (OSError, UnicodeDecodeError, ezdxf.DXFError) as error:
		raise PreviewError(f"{path.name}: cannot read DXF ({error})") from error
	if len(document.entitydb) > max_entities:
		raise PreviewError(f"{path.name}: more than {max_entities} entities; too large to preview")
	EntityCounter(document, path.name, max_entities).count(document.modelspace())
	return document


def render_dxf_svg(
	path: Path,
	max_bytes: int = DEFAULT_MAX_BYTES,
	max_entities: int = DEFAULT_MAX_ENTITIES,
	max_svg_bytes: int = DEFAULT_MAX_SVG_BYTES,
) -> str:
	"""In-process rendering; call it only inside the sandbox (or from tests)."""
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


def dxf_to_svg(
	path: Path,
	max_bytes: int = DEFAULT_MAX_BYTES,
	max_entities: int = DEFAULT_MAX_ENTITIES,
	max_svg_bytes: int = DEFAULT_MAX_SVG_BYTES,
) -> str:
	"""Model space drawn black on white as an SVG document, page sized to the drawing in mm; runs sandboxed.

	Images are never loaded (their paths are attacker-chosen) and block references are counted before drawing.
	"""
	path = get_checked_path(path, max_bytes)
	options = {"max_bytes": max_bytes, "max_entities": max_entities, "max_svg_bytes": max_svg_bytes}
	return run_in_sandbox("dxf_svg", path, options)
