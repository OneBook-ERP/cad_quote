import json

from cad_quote.quote_request.rows import PART_INPUTS


def load_overrides(text: str | None) -> dict:
	"""Recorded overrides: {"parts": {part_number: {"revision", <field>: text}}, "welds": {drawing: text}}."""
	data = json.loads(text) if text else {}
	return {"parts": dict(data.get("parts", {})), "welds": dict(data.get("welds", {}))}


def dump_overrides(store: dict) -> str:
	return json.dumps(store, indent=1, sort_keys=True)


def get_text(value) -> str:
	return "" if value is None else str(value).strip()


def get_part_values(row) -> dict:
	"""Non-blank override texts of one part row."""
	values = {field: get_text(row.get(f"{field}_override")) for field in PART_INPUTS}
	return {field: text for field, text in values.items() if text}


def get_part_store(previous: dict, parts) -> dict:
	"""Part overrides from the rows; entries of missing parts or skipped revisions are kept."""
	store = dict(previous)
	for row in parts:
		values = get_part_values(row)
		stored = store.get(row.part_number)
		if values:
			store[row.part_number] = {"revision": row.revision, **values}
		elif stored and stored["revision"] == row.revision:
			del store[row.part_number]
	return store


def get_weld_store(previous: dict, assemblies) -> dict:
	"""Weld overrides from the rows; entries of missing assemblies are kept."""
	store = dict(previous)
	for row in assemblies:
		text = get_text(row.weld_override)
		if text:
			store[row.drawing_number] = text
		else:
			store.pop(row.drawing_number, None)
	return store


def get_override_store(previous: dict, parts, assemblies) -> dict:
	return {
		"parts": get_part_store(previous["parts"], parts),
		"welds": get_weld_store(previous["welds"], assemblies),
	}


def remove_part_override(text: str | None, part_number: str, revision: str) -> str:
	"""Store text without the part's overrides recorded for revision; raises ValueError when there are none."""
	store = load_overrides(text)
	recorded = store["parts"].get(part_number)
	if not recorded or recorded["revision"] != revision:
		raise ValueError(f"No overrides are recorded for {part_number} revision {revision}")
	del store["parts"][part_number]
	return dump_overrides(store)
