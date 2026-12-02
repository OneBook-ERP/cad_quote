from dataclasses import fields

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from cad_quote.engine.models import RateCard

TEXT_FIELDS = ("material", "profit_basis")


class CADQuoteSettings(Document):
	"""Shop rate card and quoting defaults used by the engine."""

	def validate(self):
		try:
			self.as_rate_card()
			self.get_default_quantities()
		except ValueError as error:
			frappe.throw(str(error), frappe.ValidationError)
		self.validate_hsn_code()

	def validate_hsn_code(self):
		"""With India Compliance, a set code must be a known GST HSN Code that passes its own checks."""
		self.default_hsn_code = (self.default_hsn_code or "").strip()
		if not self.default_hsn_code or "india_compliance" not in frappe.get_installed_apps():
			return
		if not frappe.db.exists("GST HSN Code", self.default_hsn_code):
			frappe.throw(
				_("Default HSN Code {0} is not a GST HSN Code").format(self.default_hsn_code),
				frappe.ValidationError,
			)
		from india_compliance.gst_india.doctype.gst_hsn_code.gst_hsn_code import validate_hsn_code

		validate_hsn_code(self.default_hsn_code)

	def as_rate_card(self) -> RateCard:
		"""Build the engine rate card from these settings."""
		values = {}
		for field in fields(RateCard):
			value = self.get(field.name)
			if value is None or value == "":
				raise ValueError(f"{field.name} is required")
			values[field.name] = value if field.name in TEXT_FIELDS else flt(value)
		return RateCard(**values)

	def get_default_quantities(self) -> list[int]:
		"""Quantity breaks to quote, in the order entered."""
		return parse_quantities(self.default_quantities)


def parse_quantities(text: str | None) -> list[int]:
	"""Parse "1,5,10" into distinct positive integers in input order; raise ValueError on anything else."""
	parts = [part.strip() for part in (text or "").split(",")]
	if not all(part.isascii() and part.isdigit() and int(part) > 0 for part in parts):
		raise ValueError(f"Quantities must be positive whole numbers separated by commas, got {text!r}")
	quantities = [int(part) for part in parts]
	if len(set(quantities)) != len(quantities):
		raise ValueError(f"Quantities must not repeat, got {text!r}")
	return quantities


def get_default_quantities() -> list[int]:
	"""Quantity breaks from the saved CAD Quote Settings."""
	return frappe.get_single("CAD Quote Settings").get_default_quantities()


def get_rate_card() -> RateCard:
	"""Engine rate card from the saved CAD Quote Settings."""
	return frappe.get_single("CAD Quote Settings").as_rate_card()
