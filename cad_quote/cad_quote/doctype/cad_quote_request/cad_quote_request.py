import json
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

import frappe
from frappe import _
from frappe.model.document import Document

from cad_quote.cad_quote.doctype.cad_quote_settings.cad_quote_settings import (
	get_default_quantities,
	get_rate_card,
	parse_quantities,
)
from cad_quote.engine.assembly import find_duplicate_groups
from cad_quote.engine.costing import AssemblyRequest, price_tiers
from cad_quote.engine.models import AssemblyAnalysis, RateCard
from cad_quote.engine.pipeline import flag_duplicate_groups
from cad_quote.quote_request.rows import (
	PART_INPUTS,
	get_assembly_row,
	get_engine_confidence,
	get_flag_row,
	get_part_input,
	get_part_override,
	get_part_row,
	get_weld_override,
)

FILE_KINDS = {".pdf": "PDF", ".step": "STEP", ".stp": "STEP", ".dxf": "DXF"}
ACTIVE_STATUSES = ("Queued", "Processing")
JOB_TIMEOUT_SECONDS = 1800


class CADQuoteRequest(Document):
	"""Customer CAD files turned into analysed parts and tier prices for review."""

	def validate(self):
		if not self.quantities:
			self.quantities = ",".join(map(str, get_default_quantities()))
		for row in self.files:
			row.kind = FILE_KINDS.get(Path(row.file or "").suffix.lower(), "Other")
		try:
			self.get_quantities()
			self.validate_overrides()
		except ValueError as error:
			frappe.throw(str(error), frappe.ValidationError)

	def validate_overrides(self):
		for row in self.parts:
			for field in PART_INPUTS:
				get_part_override(row, field)
		for row in self.assemblies:
			get_weld_override(row)

	def get_quantities(self) -> list[int]:
		"""Quantity breaks to price, first one is the quoted quantity."""
		return parse_quantities(self.quantities)

	@frappe.whitelist(methods=["POST"])
	def generate(self):
		"""Queue parsing and pricing; a request already queued or running is not queued again."""
		if not self.files:
			frappe.throw(_("Attach the drawing PDF and STEP files first."), frappe.ValidationError)
		status = frappe.db.get_value(self.doctype, self.name, "status", for_update=True)
		if status in ACTIVE_STATUSES:
			frappe.msgprint(_("This request is already {0}.").format(_(status)))
			return
		self.status = "Queued"
		self.error = None
		self.save()
		frappe.enqueue(
			"cad_quote.jobs.run_request",
			queue="long",
			timeout=JOB_TIMEOUT_SECONDS,
			request_name=self.name,
			job_id=f"cad_quote:{self.name}",
			deduplicate=True,
			enqueue_after_commit=True,
		)

	@frappe.whitelist(methods=["POST"])
	def reprice(self):
		"""Price again from the stored part rows and overrides, without re-parsing the files."""
		if self.status == "Failed" or not self.parts:
			frappe.throw(_("Only a parsed request without errors can be repriced."), frappe.ValidationError)
		self.set_effective_values()
		try:
			self.set_prices(get_rate_card())
		except ValueError as error:
			frappe.throw(str(error), frappe.ValidationError)
		self.save()

	def get_file_paths(self) -> dict[str, Path]:
		"""Uploaded file name to on-disk path for each attached file."""
		paths = {}
		for row in self.files:
			file_doc = frappe.get_doc("File", self.get_file_doc_name(row.file))
			path = Path(file_doc.get_full_path())
			if file_doc.file_name in paths:
				raise ValueError(f"{file_doc.file_name} is attached twice")
			if not path.is_file():
				raise ValueError(f"{file_doc.file_name}: file is missing on disk")
			paths[file_doc.file_name] = path
		return paths

	def get_file_doc_name(self, file_url: str) -> str:
		attached = {"attached_to_doctype": self.doctype, "attached_to_name": self.name}
		name = frappe.db.get_value("File", {"file_url": file_url, **attached}) or frappe.db.get_value(
			"File", {"file_url": file_url}
		)
		if not name:
			raise ValueError(f"{file_url}: attached file not found")
		return name

	def rebuild(self, analyses: dict[str, AssemblyAnalysis]):
		"""Replace assemblies, parts and flags with fresh analysis rows, keeping recorded overrides."""
		part_overrides = {
			row.part_number: {f"{field}_override": row.get(f"{field}_override") for field in PART_INPUTS}
			for row in self.parts
		}
		weld_overrides = {row.drawing_number: row.weld_override for row in self.assemblies}
		for table in ("assemblies", "parts", "review_flags"):
			self.set(table, [])
		for drawing_number, analysis in analyses.items():
			self.append(
				"assemblies",
				{**get_assembly_row(analysis), "weld_override": weld_overrides.get(drawing_number)},
			)
			for part in analysis.parts:
				self.append(
					"parts", {**get_part_row(analysis, part), **part_overrides.get(part.part_number, {})}
				)
			for flag in analysis.flags:
				self.append("review_flags", get_flag_row(flag, drawing_number))
		self.set_duplicates(analyses)
		self.set_effective_values()

	def set_duplicates(self, analyses: dict[str, AssemblyAnalysis]):
		"""Point each later copy of identical geometry at the first part, which pays the setup."""
		assemblies = {row.part_number: row.assembly for row in self.parts}
		for flag in flag_duplicate_groups(analyses):
			self.append("review_flags", get_flag_row(flag, assemblies.get(flag.part_number)))
		hashes = {row.part_number: row.geometry_hash for row in self.parts if row.geometry_hash}
		duplicate_of = {
			member: first for first, *others in find_duplicate_groups(hashes) for member in others
		}
		for row in self.parts:
			row.duplicate_of = duplicate_of.get(row.part_number)

	def set_effective_values(self):
		"""Confidence, weld length used and OVERRIDE_APPLIED flags from the current overrides."""
		self.set("review_flags", [row for row in self.review_flags if row.code != "OVERRIDE_APPLIED"])
		for row in self.parts:
			self.set_part_confidence(row)
		for row in self.assemblies:
			override = get_weld_override(row)
			row.weld_length_mm = row.weld_estimated_length if override is None else override
			row.weld_confidence = "manual" if override is not None else get_engine_confidence(row)["weld"]
			if override is not None:
				self.add_override_flag(
					row.drawing_number, None, "weld length", row.weld_estimated_length, override
				)

	def set_part_confidence(self, row):
		engine_confidence = get_engine_confidence(row)
		for field in PART_INPUTS:
			override = get_part_override(row, field)
			row.set(f"{field}_confidence", "manual" if override is not None else engine_confidence[field])
			if override is not None:
				self.add_override_flag(row.assembly, row.part_number, field, row.get(field), override)

	def add_override_flag(self, assembly: str, part_number: str | None, label: str, derived, override):
		message = f"{label} overridden: derived {derived}, used {override}"
		self.append(
			"review_flags",
			{
				"code": "OVERRIDE_APPLIED",
				"severity": "info",
				"message": message,
				"part_number": part_number,
				"assembly": assembly,
			},
		)

	def get_error_flag_summary(self) -> str:
		"""One line per assembly listing its error flag codes; empty when none."""
		codes = defaultdict(set)
		for row in self.review_flags:
			if row.severity == "error":
				codes[row.assembly].add(row.code)
		return "; ".join(
			f"{assembly}: refused to price; error flags: {', '.join(sorted(found))}"
			for assembly, found in codes.items()
		)

	def get_pricing_request(self) -> AssemblyRequest:
		"""Engine request from the stored rows, in assembly row order."""
		request = {}
		for row in self.assemblies:
			if row.weld_length_mm is None:
				raise ValueError(f"{row.drawing_number}: no weld length; enter a weld override")
			parts = [get_part_input(part) for part in self.parts if part.assembly == row.drawing_number]
			request[row.drawing_number] = (parts, row.weld_length_mm)
		return request

	def set_prices(self, card: RateCard):
		"""Price every quantity break as one request; raises ValueError for unpriceable inputs."""
		quantities = self.get_quantities()
		tiers = price_tiers(self.get_pricing_request(), card, quantities)
		first = tiers[quantities[0]]
		for row in self.assemblies:
			row.unit_price = first[row.drawing_number].unit_price
			row.quoted_unit_price = first[row.drawing_number].quoted_unit_price
			row.tier_prices = json.dumps(
				{
					str(quantity): {
						"unit_price": prices[row.drawing_number].unit_price,
						"quoted_unit_price": prices[row.drawing_number].quoted_unit_price,
					}
					for quantity, prices in tiers.items()
				}
			)
		part_costs = {line.part_number: line.total for price in first.values() for line in price.parts}
		for row in self.parts:
			row.part_cost = part_costs[row.part_number]
		self.rate_card_snapshot = json.dumps(asdict(card), indent=1)

	def set_result(self, card: RateCard):
		"""Ready for Review with prices, or Failed when error flags or the inputs refuse a price."""
		summary = self.get_error_flag_summary()
		if summary:
			self.mark_failed(summary)
			return
		try:
			self.set_prices(card)
		except ValueError as error:
			self.mark_failed(str(error))
			return
		self.status = "Ready for Review"

	def mark_failed(self, message: str, clear_rows: bool = False):
		self.status = "Failed"
		self.error = message
		if clear_rows:
			for table in ("assemblies", "parts", "review_flags"):
				self.set(table, [])
