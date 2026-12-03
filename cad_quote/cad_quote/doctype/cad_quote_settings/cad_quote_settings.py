from dataclasses import fields

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from cad_quote.engine.models import RateCard

TEXT_FIELDS = ("material", "profit_basis")
TAX_TEMPLATE_FIELDS = ("sales_taxes_template", "in_state_tax_template", "out_of_state_tax_template")


class CADQuoteSettings(Document):
	"""Shop rate card and quoting defaults used by the engine."""

	def validate(self):
		try:
			self.as_rate_card()
			self.get_default_quantities()
		except ValueError as error:
			frappe.throw(str(error), frappe.ValidationError)
		self.validate_hsn_code()
		self.validate_tax_templates()

	def validate_tax_templates(self):
		"""Each changed template is an enabled one of the default company; in-state and out-of-state differ."""
		company = get_default_company()
		for fieldname in TAX_TEMPLATE_FIELDS:
			template = self.get(fieldname)
			if not template or not self.has_value_changed(fieldname):
				continue
			filters = {"name": template, "company": company, "disabled": 0}
			if not frappe.db.exists("Sales Taxes and Charges Template", filters):
				frappe.throw(
					_("{0}: {1} is not an enabled Sales Taxes and Charges Template of {2}").format(
						_(self.meta.get_label(fieldname)), template, company
					),
					frappe.ValidationError,
				)
		if self.in_state_tax_template and self.in_state_tax_template == self.out_of_state_tax_template:
			frappe.throw(
				_("In-state and Out-of-state Tax Templates must not be the same template"),
				frappe.ValidationError,
			)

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


def get_default_company() -> str | None:
	"""The site's default company (Global Defaults), not the user's own default."""
	return frappe.db.get_single_value("Global Defaults", "default_company") or None


def get_default_quantities() -> list[int]:
	"""Quantity breaks from the saved CAD Quote Settings."""
	return frappe.get_single("CAD Quote Settings").get_default_quantities()


def get_rate_card() -> RateCard:
	"""Engine rate card from the saved CAD Quote Settings."""
	return frappe.get_single("CAD Quote Settings").as_rate_card()
