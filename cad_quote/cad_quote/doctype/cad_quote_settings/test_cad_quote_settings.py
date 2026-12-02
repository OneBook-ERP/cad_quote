from dataclasses import fields

import frappe
from frappe.tests import IntegrationTestCase

from cad_quote.cad_quote.doctype.cad_quote_settings.cad_quote_settings import (
	TAX_TEMPLATE_FIELDS,
	get_default_quantities,
	parse_quantities,
)
from cad_quote.engine.models import RateCard
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES, get_site_fingerprint

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES
OUT_STATE = "Output GST Out-state - FZN"
DISABLED_TEMPLATE = "Output GST In-state - FZN"


class TestCADQuoteSettings(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		cls.site_fingerprint = get_site_fingerprint()
		super().setUpClass()

	def test_class_setup_commits_no_erpnext_test_records(self):
		self.assertEqual(get_site_fingerprint(), self.site_fingerprint)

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

	def test_cleared_rate_is_refused(self):
		settings = frappe.new_doc("CAD Quote Settings")
		settings.setup_charge = None
		with self.assertRaises(ValueError):
			settings.as_rate_card()

	def test_zero_rate_is_allowed(self):
		settings = frappe.new_doc("CAD Quote Settings")
		settings.setup_charge = 0
		self.assertEqual(settings.as_rate_card().setup_charge, 0.0)

	def test_parse_quantities(self):
		self.assertEqual(parse_quantities(" 1, 5 ,10,25,50 "), [1, 5, 10, 25, 50])
		self.assertEqual(parse_quantities("10,1"), [10, 1])
		for junk in ("", "1,,5", "1,a", "0,5", "-1", "2.5", "5,5", "\u0661"):
			with self.subTest(junk=junk), self.assertRaises(ValueError):
				parse_quantities(junk)

	def test_get_default_quantities(self):
		self.assertEqual(get_default_quantities(), [1, 5, 10, 25, 50])

	def test_junk_quantities_are_refused_on_save(self):
		settings = frappe.get_single("CAD Quote Settings")
		settings.default_quantities = "1,ten"
		with self.assertRaises(frappe.ValidationError):
			settings.save()

	def test_tax_templates_must_be_enabled_templates_of_the_company(self):
		frappe.db.set_value("Sales Taxes and Charges Template", DISABLED_TEMPLATE, "disabled", 1)
		self.addCleanup(
			frappe.db.set_value, "Sales Taxes and Charges Template", DISABLED_TEMPLATE, "disabled", 0
		)
		for fieldname in TAX_TEMPLATE_FIELDS:
			settings = frappe.new_doc("CAD Quote Settings")
			settings.set(fieldname, OUT_STATE)
			settings.validate()
			for template in ("CQTEST missing template", DISABLED_TEMPLATE):
				with self.subTest(fieldname=fieldname, template=template):
					settings.set(fieldname, template)
					with self.assertRaisesRegex(frappe.ValidationError, "enabled Sales Taxes"):
						settings.validate()

	def test_unchanged_disabled_template_does_not_block_other_saves(self):
		frappe.db.set_value("Sales Taxes and Charges Template", DISABLED_TEMPLATE, "disabled", 1)
		self.addCleanup(
			frappe.db.set_value, "Sales Taxes and Charges Template", DISABLED_TEMPLATE, "disabled", 0
		)
		settings = frappe.new_doc("CAD Quote Settings")
		settings.in_state_tax_template = DISABLED_TEMPLATE
		settings._doc_before_save = frappe.copy_doc(settings)
		settings.setup_charge = 300
		settings.validate()

	def test_in_state_and_out_of_state_must_differ(self):
		settings = frappe.new_doc("CAD Quote Settings")
		settings.in_state_tax_template = OUT_STATE
		settings.out_of_state_tax_template = OUT_STATE
		with self.assertRaisesRegex(frappe.ValidationError, "must not be the same"):
			settings.validate()
