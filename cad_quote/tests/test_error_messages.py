from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import UnitTestCase

from cad_quote.builders import boms, quotation
from cad_quote.tests.base import ERPNEXT_LINK_DEPENDENCIES

IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES


def hostile_translation(index: int):
	"""A translated template that reaches through the exception object's attributes."""
	return lambda message: f"{{{index}.__class__.__name__}}"


class TestErrorMessages(UnitTestCase):
	def test_bom_cancel_error_reaches_a_translation_only_as_text(self):
		bom = MagicMock()
		bom.cancel.side_effect = frappe.ValidationError("linked to a Sales Order")
		with (
			patch.object(boms.frappe, "get_doc", return_value=bom),
			patch.object(boms, "_", hostile_translation(2)),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "^str$"):
				boms.cancel_bom("BOM-CQTEST-001", "CQTEST-ITEM")

	def test_quotation_save_error_reaches_a_translation_only_as_text(self):
		draft = MagicMock()
		draft.save.side_effect = frappe.ValidationError("place of supply missing")
		request = frappe._dict(name="CQR-CQTEST")
		with patch.object(quotation, "_", hostile_translation(1)):
			with self.assertRaisesRegex(frappe.ValidationError, "^str$"):
				quotation.save_quotation(draft, request)
