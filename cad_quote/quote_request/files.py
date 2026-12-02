from pathlib import Path

import frappe

FILE_KINDS = {".pdf": "PDF", ".step": "STEP", ".stp": "STEP", ".dxf": "DXF"}
CONTENT_HASH_SUFFIX_LENGTH = 6
FORBIDDEN_KEY_TEXT = ("/", "\\", "..")


def get_file_doc(request, file_url: str):
	"""The File behind a file row: attached to this request, or the current user's own unattached upload."""
	name = frappe.db.get_value(
		"File",
		{"file_url": file_url, "attached_to_doctype": request.doctype, "attached_to_name": request.name},
	) or frappe.db.get_value(
		"File", {"file_url": file_url, "attached_to_name": ["is", "not set"], "owner": frappe.session.user}
	)
	if not name:
		raise ValueError(f"{file_url}: no file attached to this request")
	return frappe.get_doc("File", name)


def get_default_assembly_key(file_doc) -> str:
	"""Uploaded name without extension, minus the content-hash suffix Frappe adds on a name clash."""
	stem = Path(file_doc.file_name).stem
	suffix = (file_doc.content_hash or "")[-CONTENT_HASH_SUFFIX_LENGTH:]
	if suffix and len(stem) > len(suffix) and stem.endswith(suffix):
		return stem[: -len(suffix)]
	return stem


def get_staged_name(row) -> str:
	"""Name the engine groups by: assembly key plus the file's extension."""
	return f"{row.assembly_key}{Path(row.file).suffix}"


def validate_assembly_key(row):
	"""Refuse a key that is empty, padded with spaces or could act as a path."""
	key = row.assembly_key or ""
	if not key:
		raise ValueError(f"File row {row.idx}: assembly key is empty")
	if key != key.strip():
		raise ValueError(f"File row {row.idx}: assembly key {key!r} starts or ends with a space")
	if any(text in key for text in FORBIDDEN_KEY_TEXT):
		raise ValueError(f"File row {row.idx}: assembly key {key!r} must not contain /, \\ or ..")


def set_file_rows(request):
	"""Kind and default assembly key per file row; a repeated key and kind raises ValueError."""
	seen = {}
	for row in request.files:
		suffix = Path(row.file or "").suffix.lower()
		row.kind = FILE_KINDS.get(suffix, "Other")
		if not (row.assembly_key or "").strip():
			row.assembly_key = get_default_assembly_key(get_file_doc(request, row.file))
		validate_assembly_key(row)
		slot = (row.assembly_key, suffix if row.kind == "Other" else row.kind)
		if slot in seen:
			raise ValueError(
				f"File rows {seen[slot]} and {row.idx} are both {slot[1]} files of assembly "
				f"{row.assembly_key}; change one assembly key"
			)
		seen[slot] = row.idx


def get_file_paths(request) -> dict[str, Path]:
	"""Assembly key plus extension to on-disk path for each file row."""
	paths = {}
	for row in request.files:
		file_doc = get_file_doc(request, row.file)
		path = Path(file_doc.get_full_path())
		if not path.is_file():
			raise ValueError(f"{file_doc.file_name}: file is missing on disk")
		paths[get_staged_name(row)] = path
	return paths
