from dataclasses import fields

import frappe
from frappe.tests import IntegrationTestCase

from cad_quote.cad_quote.doctype.cad_quote_settings.cad_quote_settings import (
	get_default_quantities,
	parse_quantities,
)
from cad_quote.engine.models import RateCard

# ERPNext's test records for this link bootstrap and commit _Test masters into the site.
IGNORE_TEST_RECORD_DEPENDENCIES = ("Sales Taxes and Charges Template",)


class TestCADQuoteSettings(IntegrationTestCase):
	def test_defaults_match_rate_card(self):
		settings = frappe.new_doc("CAD Quote Settings")
		for field in fields(RateCard):
			with self.subTest(field=field.name):
				self.assertEqual(settings.get(field.name), field.default)
		self.assertEqual(settings.as_rate_card(), RateCard())

	def test_extra_defaults(self):
		settings = frappe.new_doc("CAD Quote Settings")
		self.assertEqual(settings.default_quantities, "1,5,10,25,50")
		self.assertEqual(settings.cad_density_g_cc, 8.0)
		self.assertIsNone(settings.sales_taxes_template)

	def test_as_rate_card_reflects_changed_setup_charge(self):
		settings = frappe.get_single("CAD Quote Settings")
		settings.setup_charge = 350
		settings.save()
		card = frappe.get_single("CAD Quote Settings").as_rate_card()
		self.assertEqual(card.setup_charge, 350.0)

	def test_invalid_rate_card_is_refused_on_save(self):
		settings = frappe.get_single("CAD Quote Settings")
		settings.density_g_cc = 0
		with self.assertRaises(frappe.ValidationError):
			settings.save()

	def test_profit_on_price_at_100_percent_is_refused(self):
		settings = frappe.get_single("CAD Quote Settings")
		settings.profit_basis = "on_price"
		settings.profit_pct = 1
		with self.assertRaises(frappe.ValidationError):
			settings.save()

	def test_parse_quantities(self):
		self.assertEqual(parse_quantities(" 1, 5 ,10,25,50 "), [1, 5, 10, 25, 50])
		for junk in ("", "1,,5", "1,a", "0,5", "-1", "2.5", "5,5"):
			with self.subTest(junk=junk), self.assertRaises(ValueError):
				parse_quantities(junk)

	def test_get_default_quantities(self):
		self.assertEqual(get_default_quantities(), [1, 5, 10, 25, 50])

	def test_junk_quantities_are_refused_on_save(self):
		settings = frappe.get_single("CAD Quote Settings")
		settings.default_quantities = "1,ten"
		with self.assertRaises(frappe.ValidationError):
			settings.save()
