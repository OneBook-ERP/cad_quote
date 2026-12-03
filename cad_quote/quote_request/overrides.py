import json
from collections import defaultdict

from cad_quote.quote_request.rows import PART_INPUTS


def load_overrides(text: str | None, assemblies=()) -> dict:
	"""Recorded overrides: {"parts": {part_number: {"revision", <field>: text}}, "welds": {drawing: {"revision", "value"}}}.

	A plain weld text stored before revisions were recorded belongs to that assembly row's revision.
	"""
	data = json.loads(text) if text else {}
	revisions = {row.drawing_number: row.revision for row in assemblies}
	welds = {
		drawing: value if isinstance(value, dict) else {"revision": revisions.get(drawing), "value": value}
		for drawing, value in data.get("welds", {}).items()
	}
	return {"parts": dict(data.get("parts", {})), "welds": welds}


def dump_overrides(store: dict) -> str:
	return json.dumps(store, indent=1, sort_keys=True)


def get_text(value) -> str:
	return "" if value is None else str(value).strip()


def get_part_values(row) -> dict:
	"""Non-blank override texts of one part row."""
	values = {field: get_text(row.get(f"{field}_override")) for field in PART_INPUTS}
	return {field: text for field, text in values.items() if text}


def get_part_store(previous: dict, parts) -> dict:
	"""Part overrides by part number; a value on any row of the part applies to all its rows.

	The entry goes only when every row of the part is blank; entries of missing parts or skipped
	revisions are kept.
	"""
	store = dict(previous)
	rows_by_part = defaultdict(list)
	for row in parts:
		rows_by_part[row.part_number].append(row)
	for part_number, rows in rows_by_part.items():
		values = get_merged_part_values(rows)
		stored = store.get(part_number)
		if values:
			store[part_number] = {"revision": rows[0].revision, **values}
		elif stored and stored["revision"] == rows[0].revision:
			del store[part_number]
	return store


def get_merged_part_values(rows) -> dict:
	"""Non-blank override texts of all rows of one part; raises ValueError when two rows disagree."""
	merged, sources = {}, {}
	for row in rows:
		for field, text in get_part_values(row).items():
			if field in merged and merged[field] != text:
				raise ValueError(
					f"{row.part_number} {field} override differs between rows {sources[field]} and {row.idx} "
					f"({merged[field]!r} and {text!r}); enter one value"
				)
			merged.setdefault(field, text)
			sources.setdefault(field, row.idx)
	return merged


def apply_part_store(parts, store: dict):
	"""Show each recorded part override on every row of that part and revision."""
	for row in parts:
		recorded = store.get(row.part_number)
		if recorded and recorded["revision"] == row.revision:
			for field in PART_INPUTS:
				row.set(f"{field}_override", recorded.get(field))


def get_weld_store(previous: dict, assemblies) -> dict:
	"""Weld overrides from the rows with their revision; entries of missing assemblies or skipped revisions are kept."""
	store = dict(previous)
	for row in assemblies:
		text = get_text(row.weld_override)
		stored = store.get(row.drawing_number)
		if text:
			store[row.drawing_number] = {"revision": row.revision, "value": text}
		elif stored and stored["revision"] == row.revision:
			del store[row.drawing_number]
	return store


def get_override_store(previous: dict, parts, assemblies) -> dict:
	return {
		"parts": get_part_store(previous["parts"], parts),
		"welds": get_weld_store(previous["welds"], assemblies),
	}


def remove_stored_override(text: str | None, name: str, revision: str) -> str:
	"""Store text without the overrides of a part or assembly recorded for revision; ValueError when none."""
	store = load_overrides(text)
	for kind in ("parts", "welds"):
		recorded = store[kind].get(name)
		if recorded and recorded["revision"] == revision:
			del store[kind][name]
			return dump_overrides(store)
	raise ValueError(f"No overrides are recorded for {name} revision {revision}")
