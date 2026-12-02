from dataclasses import fields

import frappe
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

	def as_rate_card(self) -> RateCard:
		"""Build the engine rate card from these settings."""
		values = {}
		for field in fields(RateCard):
			value = self.get(field.name)
			values[field.name] = value if field.name in TEXT_FIELDS else flt(value)
		return RateCard(**values)

	def get_default_quantities(self) -> list[int]:
		return parse_quantities(self.default_quantities)


def parse_quantities(text: str | None) -> list[int]:
	"""Parse "1,5,10" into distinct positive integers; raise ValueError on anything else."""
	parts = [part.strip() for part in (text or "").split(",")]
	if not all(part.isdigit() and int(part) > 0 for part in parts):
		raise ValueError(
			f"Default quantities must be positive whole numbers separated by commas, got {text!r}"
		)
	quantities = [int(part) for part in parts]
	if len(set(quantities)) != len(quantities):
		raise ValueError(f"Default quantities must not repeat, got {text!r}")
	return quantities


def get_default_quantities() -> list[int]:
	return frappe.get_single("CAD Quote Settings").get_default_quantities()
