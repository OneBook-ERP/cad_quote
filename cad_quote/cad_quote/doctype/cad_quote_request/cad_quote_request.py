import json
from dataclasses import asdict
from datetime import timedelta

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_datetime, now_datetime
from frappe.utils.background_jobs import is_job_enqueued

from cad_quote.builders.quotation import create_quotation
from cad_quote.cad_quote.doctype.cad_quote_settings.cad_quote_settings import (
	get_default_quantities,
	get_rate_card,
	parse_quantities,
)
from cad_quote.engine.assembly import find_duplicate_groups
from cad_quote.engine.costing import AssemblyRequest, price_tiers
from cad_quote.engine.models import AssemblyAnalysis, Flag, RateCard
from cad_quote.engine.pipeline import flag_duplicate_groups
from cad_quote.quote_request.files import has_files_changed, set_file_rows, validate_files_unchanged
from cad_quote.quote_request.overrides import (
	apply_part_store,
	dump_overrides,
	get_override_store,
	load_overrides,
	remove_stored_override,
)
from cad_quote.quote_request.rows import (
	BUILDER_FLAGS,
	PART_INPUTS,
	get_assembly_row,
	get_engine_confidence,
	get_error_flag_summary,
	get_flag_row,
	get_override_flag_row,
	get_part_input,
	get_part_override,
	get_part_row,
	get_weld_override,
)

ACTIVE_STATUSES = ("Queued", "Processing")
JOB_TIMEOUT_SECONDS = 1800
STALE_AFTER = timedelta(minutes=15)
RESULT_TABLES = ("assemblies", "parts", "review_flags")


class CADQuoteRequest(Document):
	"""Customer CAD files turned into analysed parts and tier prices for review."""

	def validate(self):
		if not self.quantities:
			self.quantities = ",".join(str(quantity) for quantity in get_default_quantities())
		try:
			self.get_quantities()
			set_file_rows(self)
			self.validate_overrides()
			overrides_changed = self.record_overrides()
		except ValueError as error:
			frappe.throw(str(error), frappe.ValidationError)
		if self.needs_reprice(overrides_changed):
			self.set_effective_values()
			self.set_result(get_rate_card(), raise_price_errors=True)

	def onload(self):
		self.set_onload("files_changed", has_files_changed(self))

	def validate_overrides(self):
		for row in self.parts:
			for field in PART_INPUTS:
				get_part_override(row, field)
		for row in self.assemblies:
			get_weld_override(row)

	def record_overrides(self) -> bool:
		"""Keep overrides in their own store; returns whether a saved request's overrides changed."""
		before = self.get_doc_before_save()
		previous = load_overrides(before.overrides, before.assemblies) if before else load_overrides(None)
		store = get_override_store(previous, self.parts, self.assemblies)
		apply_part_store(self.parts, store["parts"])
		self.overrides = dump_overrides(store)
		return bool(before) and store != previous

	def needs_reprice(self, overrides_changed: bool) -> bool:
		"""Changed overrides or quantities price the stored rows again in the same save."""
		quantities_changed = bool(self.get_doc_before_save()) and self.has_value_changed("quantities")
		changed = overrides_changed or quantities_changed
		return changed and bool(self.parts) and self.status not in ACTIVE_STATUSES

	def get_quantities(self) -> list[int]:
		"""Quantity breaks to price, first one is the quoted quantity."""
		return parse_quantities(self.quantities)

	@property
	def job_id(self) -> str:
		return f"cad_quote:{self.name}"

	def is_job_stale(self, modified) -> bool:
		"""Queued or Processing without a live job and without an update for STALE_AFTER."""
		return get_datetime(modified) < now_datetime() - STALE_AFTER and not is_job_enqueued(self.job_id)

	@frappe.whitelist(methods=["POST"])
	def generate(self):
		"""Queue parsing and pricing; a live queued or running job is not queued again, a stale one is."""
		if not self.files:
			frappe.throw(_("Attach the drawing PDF and STEP files first."), frappe.ValidationError)
		status, modified = frappe.db.get_value(
			self.doctype, self.name, ["status", "modified"], for_update=True
		)
		if status in ACTIVE_STATUSES:
			if not self.is_job_stale(modified):
				frappe.msgprint(_("This request is already {0}.").format(_(status)))
				return
			frappe.logger("cad_quote").warning(f"{self.name}: {status} job is stale; queuing it again")
		self.status = "Queued"
		self.error = None
		self.save()
		frappe.enqueue(
			"cad_quote.jobs.run_request",
			queue="long",
			timeout=JOB_TIMEOUT_SECONDS,
			request_name=self.name,
			job_id=self.job_id,
			deduplicate=True,
			enqueue_after_commit=True,
		)

	@frappe.whitelist(methods=["POST"])
	def reprice(self):
		"""Price again from the stored rows and overrides with the CURRENT settings, without re-parsing.

		Rewrites rate_card_snapshot; a request still being processed or without part rows is refused.
		"""
		if self.status in ACTIVE_STATUSES:
			frappe.throw(
				_("This request is {0}; wait for it, or click Generate if the run stopped.").format(
					_(self.status)
				),
				frappe.ValidationError,
			)
		if not self.parts:
			frappe.throw(
				_("There are no part rows to price; generate the request first."), frappe.ValidationError
			)
		validate_files_unchanged(self)
		summary = get_error_flag_summary(self.review_flags)
		if summary:
			message = _("Reprice cannot clear error flags; fix the files and click Generate. {0}")
			frappe.throw(message.format(summary), frappe.ValidationError)
		self.set_effective_values()
		self.set_result(get_rate_card(), raise_price_errors=True)
		self.save()

	@frappe.whitelist(methods=["POST"])
	def create_quotation(self) -> str:
		"""Build Items and BOMs and create or refresh the draft Quotation; returns its name."""
		name = create_quotation(self)
		self.reload()
		return name

	@frappe.whitelist(methods=["POST"])
	def clear_stored_override(self, part_number: str, revision: str):
		"""Forget overrides recorded for another revision of a part (or an assembly's weld), with its flag."""
		self.check_permission("write")
		try:
			stored = remove_stored_override(self.overrides, part_number, revision)
		except ValueError as error:
			frappe.throw(str(error), frappe.ValidationError)
		self.db_set("overrides", stored)
		self.set("review_flags", [row for row in self.review_flags if not is_stale_flag(row, part_number)])
		self.save()

	def rebuild(self, analyses: dict[str, AssemblyAnalysis]):
		"""Replace assemblies, parts and flags with fresh analysis rows and re-apply recorded overrides."""
		store = load_overrides(self.overrides, self.assemblies)
		for table in RESULT_TABLES:
			self.set(table, [])
		for drawing_number, analysis in analyses.items():
			row = self.append("assemblies", get_assembly_row(analysis))
			self.apply_weld_override(row, store["welds"].get(drawing_number))
			for part in analysis.parts:
				row = self.append("parts", get_part_row(analysis, part))
				self.apply_part_overrides(row, store["parts"].get(part.part_number))
			for flag in analysis.flags:
				self.append("review_flags", get_flag_row(flag, drawing_number))
		self.set_duplicates(analyses)
		self.set_effective_values()

	def apply_weld_override(self, row, recorded: dict | None):
		"""A recorded weld length applies only to the revision it was entered for."""
		if not recorded:
			return
		if recorded["revision"] != row.revision:
			message = (
				f"weld override recorded for revision {recorded['revision']} not applied to revision "
				f"{row.revision}; check the weld length and enter it again"
			)
			flag = Flag("OVERRIDE_REVISION_CHANGED", "warn", message)
			self.append("review_flags", get_flag_row(flag, row.drawing_number))
			return
		row.weld_override = recorded["value"]

	def apply_part_overrides(self, row, recorded: dict | None):
		"""Recorded overrides apply only to the revision they were entered for."""
		if not recorded:
			return
		if recorded["revision"] != row.revision:
			message = (
				f"overrides recorded for revision {recorded['revision']} not applied to revision "
				f"{row.revision}; check the part and enter them again"
			)
			flag = Flag("OVERRIDE_REVISION_CHANGED", "warn", message, row.part_number)
			self.append("review_flags", get_flag_row(flag, row.assembly))
			return
		for field in PART_INPUTS:
			row.set(f"{field}_override", recorded.get(field))

	def set_duplicates(self, analyses: dict[str, AssemblyAnalysis]):
		"""Point each later copy of identical geometry at the first part, which pays the setup.

		Rows sharing a part number are one part: the engine charges its setup once, in its first assembly.
		"""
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
		"""Confidence, weld length used and OVERRIDE_APPLIED flags; builder flags are dropped."""
		dropped = ("OVERRIDE_APPLIED", *BUILDER_FLAGS)
		self.set("review_flags", [row for row in self.review_flags if row.code not in dropped])
		for row in self.parts:
			self.set_part_confidence(row)
		for row in self.assemblies:  # nosemgrep: frappe-modifying-child-tables-while-iterating - appends to review_flags, not assemblies
			override = get_weld_override(row)
			row.weld_length_mm = row.weld_estimated_length if override is None else override
			row.weld_confidence = "manual" if override is not None else get_engine_confidence(row)["weld"]
			if override is not None:
				self.append(
					"review_flags",
					get_override_flag_row(
						row.drawing_number, None, "weld length", row.weld_estimated_length, override
					),
				)

	def set_part_confidence(self, row):
		engine_confidence = get_engine_confidence(row)
		for field in PART_INPUTS:
			override = get_part_override(row, field)
			row.set(f"{field}_confidence", "manual" if override is not None else engine_confidence[field])
			if override is not None:
				flag = get_override_flag_row(row.assembly, row.part_number, field, row.get(field), override)
				self.append("review_flags", flag)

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
		part_costs = {
			(assembly, line.part_number): line.total
			for assembly, price in first.items()
			for line in price.parts
		}
		for row in self.parts:
			row.part_cost = part_costs[(row.assembly, row.part_number)]
		self.rate_card_snapshot = json.dumps(asdict(card), indent=1)

	def set_result(self, card: RateCard, raise_price_errors: bool = False):
		"""Ready for Review with prices, or Failed when error flags or the inputs refuse a price."""
		summary = get_error_flag_summary(self.review_flags)
		if summary:
			self.mark_failed(summary)
			return
		try:
			self.set_prices(card)
		except ValueError as error:
			if raise_price_errors:
				frappe.throw(str(error), frappe.ValidationError)
			self.mark_failed(str(error))
			return
		self.status = "Ready for Review"
		self.error = None

	def mark_failed(self, message: str, clear_rows: bool = False):
		"""Failed never keeps a price; clear_rows also drops the analysis rows."""
		self.status = "Failed"
		self.error = message
		for row in self.assemblies:
			row.unit_price = row.quoted_unit_price = row.tier_prices = None
		for row in self.parts:
			row.part_cost = None
		if clear_rows:
			for table in RESULT_TABLES:
				self.set(table, [])


def is_stale_flag(row, name: str) -> bool:
	"""The OVERRIDE_REVISION_CHANGED flag of a part, or of an assembly's weld."""
	return row.code == "OVERRIDE_REVISION_CHANGED" and (row.part_number or row.assembly) == name
