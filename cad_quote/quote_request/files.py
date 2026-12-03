import hashlib
import json
from pathlib import Path

import frappe
from frappe import _
from frappe.utils import add_to_date, now_datetime

FILE_KINDS = {".pdf": "PDF", ".step": "STEP", ".stp": "STEP", ".dxf": "DXF"}
LEGACY_KIND = "Other"
KIND_ORDER = ("PDF", "STEP", "DXF", LEGACY_KIND)
TEMPORARY_FILE_MINUTES = 60
CONTENT_HASH_SUFFIX_LENGTH = 6
FORBIDDEN_KEY_TEXT = ("/", "\\", "..")


def get_file_doc(request, file_url: str):
	"""The File behind a file row: attached to this request, or the current user's own unattached upload.

	Desk uploads to an unsaved request attach to its temporary name; Frappe relinks them after insert,
	so the first validate looks them up by that name.
	"""
	attached = {"file_url": file_url, "attached_to_doctype": request.doctype}
	name = frappe.db.get_value("File", {**attached, "attached_to_name": request.name})
	temporary_name = get_temporary_name(request)
	if not name and temporary_name:
		recent = add_to_date(now_datetime(), minutes=-TEMPORARY_FILE_MINUTES)
		temporary = {"attached_to_name": temporary_name, "owner": frappe.session.user, "creation": (">=", recent)}
		name = frappe.db.get_value("File", {**attached, **temporary})
	name = name or frappe.db.get_value(
		"File", {"file_url": file_url, "attached_to_name": ["is", "not set"], "owner": frappe.session.user}
	)
	if not name:
		raise ValueError(f"{file_url}: no file attached to this request")
	return frappe.get_doc("File", name)


def get_temporary_name(request) -> str | None:
	"""The desk's name for the unsaved form, trusted only while inserting and only in the desk's format."""
	name = request.get("__temporary_name") or ""
	prefix = f"new-{request.doctype.lower().replace(' ', '-')}-"
	if request.is_new() and name.startswith(prefix):
		return name
	return None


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


def set_file_kind(row, saved_files: dict[str, str]):
	"""Kind from the extension, any case; another extension raises ValueError on a new or changed row.

	Rows saved before such files were refused keep the legacy kind, so the job and other saves still run.
	"""
	path = Path(row.file or "")
	row.kind = FILE_KINDS.get(path.suffix.lower())
	if row.kind:
		return
	if saved_files.get(row.name) != row.file:
		raise ValueError(f"File row {row.idx}: {path.name} is not a PDF, STEP or DXF file; remove the row")
	row.kind = LEGACY_KIND


def set_file_rows(request):
	"""Kind and default assembly key per file row, rows sorted by key then kind.

	A repeated key and kind raises ValueError, naming the rows as the user entered them.
	"""
	before = request.get_doc_before_save()
	saved_files = {row.name: row.file for row in before.files} if before else {}
	seen = {}
	for row in request.files:
		set_file_kind(row, saved_files)
		if not (row.assembly_key or "").strip():
			row.assembly_key = get_default_assembly_key(get_file_doc(request, row.file))
		validate_assembly_key(row)
		suffix = Path(row.file).suffix.lower()
		slot = (row.assembly_key, suffix if row.kind == LEGACY_KIND else row.kind)
		if slot in seen:
			raise ValueError(
				f"File rows {seen[slot]} and {row.idx} are both {slot[1]} files of assembly "
				f"{row.assembly_key}; change one assembly key"
			)
		seen[slot] = row.idx
	request.files.sort(key=lambda row: (row.assembly_key, KIND_ORDER.index(row.kind)))
	for index, row in enumerate(request.files, start=1):
		row.idx = index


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


def get_files_digest(request) -> str:
	"""Hash of what Generate reads from the file rows: file, kind and assembly key, in any row order."""
	rows = sorted((row.file, row.kind, row.assembly_key) for row in request.files)
	return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def set_files_digest(request, digest: str):
	"""Record on every file row the digest of the files the last Generate read."""
	for row in request.files:
		row.files_digest = digest


def has_files_changed(request) -> bool:
	"""Files differ from those the last Generate read; a request generated before digests counts as current."""
	if not request.assemblies:
		return False
	recorded = {row.files_digest or "" for row in request.files}
	if recorded == {""}:
		return False
	return recorded != {get_files_digest(request)}


def validate_files_unchanged(request):
	"""Prices of changed files are stale: refuse to reprice or quote them."""
	if has_files_changed(request):
		frappe.throw(_("Files changed since the last Generate; click Generate again."), frappe.ValidationError)
